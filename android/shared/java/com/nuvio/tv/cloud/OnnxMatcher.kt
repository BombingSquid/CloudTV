package com.nuvio.tv.cloud

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.util.Log
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest

internal class OnnxMatcher(private val context: Context, private val stateDir: File) {
    companion object {
        private const val TAG = "TVCloudMatcher"
        private const val ASSET_DIR = "tvcloud-matcher"
        private const val RELEASE_DIR = "matcher-v6.13"
        private const val ANDROID_GRAPH = "matcher_android.onnx"
        private const val GRAPH_SHA256 = "ece517ec7e57461a1925fd2f0d8963094faf053101df843c9bb109fac883259d"
        private const val MAX_LENGTH = 160L
        private const val EVIDENCE_WIDTH = 1767L
        private const val MAX_BATCH = 16
        private val BUNDLE_FILES = listOf(
            "release_status.json",
            "verification.json",
            "lock.json",
            "model_meta.json",
            "runtime.sha256",
            "vocab.txt",
            "matcher_int8.onnx",
            ANDROID_GRAPH
        )
        private val EXPECTED_INPUTS = setOf("input_ids", "attention_mask", "token_type_ids", "evidence")
        private val EXPECTED_OUTPUTS = setOf("logits")
    }

    private val extractLock = Any()
    private val inferLock = Any()

    @Volatile
    private var cachedModelPath: String? = null
    private var session: OrtSession? = null

    fun ensureAssetsDir(): String = synchronized(extractLock) {
        val available = runCatching { context.assets.list(ASSET_DIR)?.toSet().orEmpty() }.getOrDefault(emptySet())
        if (!BUNDLE_FILES.all { it in available }) return ""

        val targetDir = File(stateDir, RELEASE_DIR)
        if (isExtractedValid(targetDir)) return targetDir.absolutePath

        stateDir.mkdirs()
        stateDir.listFiles { file ->
            file.isDirectory && file.name.startsWith("matcher-") && file.name != RELEASE_DIR
        }?.forEach { it.deleteRecursively() }

        val staging = File(stateDir, "$RELEASE_DIR.tmp")
        staging.deleteRecursively()
        check(staging.mkdirs()) { "Unable to create matcher staging directory" }
        try {
            for (name in BUNDLE_FILES) {
                val out = File(staging, name)
                context.assets.open("$ASSET_DIR/$name").use { input ->
                    FileOutputStream(out).use { output -> input.copyTo(output, bufferSize = 256 * 1024) }
                }
            }
            if (!isExtractedValid(staging)) {
                staging.deleteRecursively()
                return ""
            }
            targetDir.deleteRecursively()
            if (!staging.renameTo(targetDir)) {
                staging.copyRecursively(targetDir, overwrite = true)
                staging.deleteRecursively()
            }
        } catch (error: Exception) {
            staging.deleteRecursively()
            Log.w(TAG, "Failed to extract matcher assets: ${error.javaClass.simpleName}")
            return ""
        }
        return targetDir.absolutePath
    }

    private fun isExtractedValid(dir: File): Boolean {
        if (!dir.isDirectory) return false
        for (name in BUNDLE_FILES) {
            val file = File(dir, name)
            if (!file.isFile || file.length() <= 0L) return false
        }
        if (sha256Hex(File(dir, ANDROID_GRAPH)) != GRAPH_SHA256) return false
        val expectedLines = runCatching { File(dir, "runtime.sha256").readLines() }.getOrNull() ?: return false
        val required = listOf("model_meta.json", "matcher_int8.onnx", "vocab.txt")
        if (expectedLines.size != required.size) return false
        return expectedLines.zip(required).all { (line, name) ->
            line == "${sha256Hex(File(dir, name))}  $name"
        }
    }

    private fun sha256Hex(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(256 * 1024)
        file.inputStream().use { stream ->
            while (true) {
                val read = stream.read(buffer)
                if (read <= 0) break
                digest.update(buffer, 0, read)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    private fun getOrCreateSession(modelPath: String): OrtSession {
        val current = session
        if (current != null && cachedModelPath == modelPath) return current
        current?.close()
        session = null
        cachedModelPath = null

        // The Android graph expands Softmax into FP32 operations and reads its
        // external tensors from the verified v6.13 model in the same directory.
        val model = File(modelPath)
        require(model.name == "matcher_int8.onnx")
        val graph = model.resolveSibling(ANDROID_GRAPH)
        check(sha256Hex(graph) == GRAPH_SHA256) { "Untrusted Android matcher graph" }
        val env = OrtEnvironment.getEnvironment()
        runCatching { env.setTelemetry(false) }
        val options = OrtSession.SessionOptions().apply {
            setIntraOpNumThreads(2)
            setInterOpNumThreads(1)
        }
        val created = try {
            env.createSession(graph.absolutePath, options)
        } finally {
            options.close()
        }
        if (created.inputNames != EXPECTED_INPUTS || created.outputNames != EXPECTED_OUTPUTS) {
            created.close()
            throw IllegalStateException("Unexpected ONNX matcher graph contract")
        }
        session = created
        cachedModelPath = modelPath
        return created
    }

    private fun directBuffer(bytes: ByteArray): ByteBuffer =
        ByteBuffer.allocateDirect(bytes.size).order(ByteOrder.LITTLE_ENDIAN).apply {
            put(bytes)
            rewind()
        }

    fun runBatch(
        modelPath: String,
        batchSize: Int,
        inputIds: ByteArray,
        attentionMask: ByteArray,
        tokenTypeIds: ByteArray,
        evidence: ByteArray
    ): FloatArray {
        require(batchSize in 1..MAX_BATCH) { "Invalid batch size: $batchSize" }
        val expectedTokenBytes = batchSize * MAX_LENGTH.toInt() * 8
        val expectedEvidenceBytes = batchSize * EVIDENCE_WIDTH.toInt() * 4
        require(inputIds.size == expectedTokenBytes) { "Unexpected input_ids byte size" }
        require(attentionMask.size == expectedTokenBytes) { "Unexpected attention_mask byte size" }
        require(tokenTypeIds.size == expectedTokenBytes) { "Unexpected token_type_ids byte size" }
        require(evidence.size == expectedEvidenceBytes) { "Unexpected evidence byte size" }

        return synchronized(inferLock) {
            val env = OrtEnvironment.getEnvironment()
            val ortSession = getOrCreateSession(modelPath)
            val tokenShape = longArrayOf(batchSize.toLong(), MAX_LENGTH)
            val evidenceShape = longArrayOf(batchSize.toLong(), EVIDENCE_WIDTH)
            var tIds: OnnxTensor? = null
            var tMask: OnnxTensor? = null
            var tTypes: OnnxTensor? = null
            var tEvidence: OnnxTensor? = null
            try {
                tIds = OnnxTensor.createTensor(env, directBuffer(inputIds).asLongBuffer(), tokenShape)
                tMask = OnnxTensor.createTensor(env, directBuffer(attentionMask).asLongBuffer(), tokenShape)
                tTypes = OnnxTensor.createTensor(env, directBuffer(tokenTypeIds).asLongBuffer(), tokenShape)
                tEvidence = OnnxTensor.createTensor(env, directBuffer(evidence).asFloatBuffer(), evidenceShape)
                val inputs = mapOf(
                    "input_ids" to tIds,
                    "attention_mask" to tMask,
                    "token_type_ids" to tTypes,
                    "evidence" to tEvidence
                )
                ortSession.run(inputs, EXPECTED_OUTPUTS).use { result ->
                    val tensor = result[0] as OnnxTensor
                    val expected = batchSize * 3
                    val buffer = tensor.floatBuffer
                    check(buffer.remaining() == expected) { "Unexpected logits size: ${buffer.remaining()}" }
                    FloatArray(expected).also { buffer.get(it) }
                }
            } finally {
                tEvidence?.close()
                tTypes?.close()
                tMask?.close()
                tIds?.close()
            }
        }
    }
}
