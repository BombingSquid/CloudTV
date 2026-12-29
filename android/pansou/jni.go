//go:build android

package main

/*
#include <jni.h>

static jsize count(JNIEnv *env, jbyteArray bytes) {
	return (*env)->GetArrayLength(env, bytes);
}
static void read_bytes(JNIEnv *env, jbyteArray bytes, jsize len, void *out) {
	if (len) (*env)->GetByteArrayRegion(env, bytes, 0, len, out);
}
static jbyteArray write_bytes(JNIEnv *env, jsize len, void *src) {
	jbyteArray result = (*env)->NewByteArray(env, len);
	if (result && len) (*env)->SetByteArrayRegion(env, result, 0, len, src);
	return result;
}
*/
import "C"
import "unsafe"

func main() {}

func readBytes(env *C.JNIEnv, input C.jbyteArray) string {
	n := C.count(env, input)
	if n <= 0 || n > 8192 {
		return ""
	}
	bytes := make([]byte, n)
	C.read_bytes(env, input, n, unsafe.Pointer(&bytes[0]))
	return string(bytes)
}

//export Java_com_nuvio_tv_cloud_PanSou_query
func Java_com_nuvio_tv_cloud_PanSou_query(env *C.JNIEnv, _ C.jobject, path, title C.jbyteArray, cachedOnly C.jboolean) C.jbyteArray {
	data := []byte(search(readBytes(env, path), readBytes(env, title), cachedOnly != 0))
	return C.write_bytes(env, C.jsize(len(data)), unsafe.Pointer(&data[0]))
}
