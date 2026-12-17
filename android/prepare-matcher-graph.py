"""Rebuild the v6.13 Android graph using onnx==1.23.2. Not needed for app builds."""
import hashlib
from pathlib import Path

import onnx
from onnx import helper
from onnx.external_data_helper import set_external_data


ASSETS = Path(__file__).resolve().parent / "overlay/assets/tvcloud-matcher"
SOURCE_SHA256 = "4b88c149804c9f6c523b209a3467f81f8c47334f6155e18e4af1cabc316ca595"


def android_graph(source):
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("Expected the frozen v6.13 INT8 graph")
    model = onnx.load_from_string(source)
    scan, = model.graph.node
    body = next(attr.g for attr in scan.attribute if attr.name == "body")

    # Keep the original FP32 softmax equation, with an explicit reduction and
    # division. Fused CPU kernels round differently before dynamic quantization.
    nodes = list(body.node)
    del body.node[:]
    body.initializer.append(helper.make_tensor("last_axis", onnx.TensorProto.INT64, [1], [-1]))
    for node in nodes:
        if node.op_type != "Softmax":
            body.node.append(node)
            continue
        if helper.get_attribute_value(node.attribute[0]) != -1:
            raise ValueError("Expected softmax over the last axis")
        x, = node.input
        y, = node.output
        body.node.extend([
            helper.make_node("ReduceMax", [x], [y + "_max"], axes=[-1], keepdims=1),
            helper.make_node("Sub", [x, y + "_max"], [y + "_shift"]),
            helper.make_node("Exp", [y + "_shift"], [y + "_exp"]),
            helper.make_node("ReduceSum", [y + "_exp", "last_axis"], [y + "_sum"], keepdims=1),
            helper.make_node("Div", [y + "_exp", y + "_sum"], [y]),
        ])

    # Reference the exact bytes in the verified model instead of shipping a
    # second copy of its INT8 weights. Protobuf offsets are byte-aligned, so
    # multi-byte tensors must remain inline for aligned loads on ARMv7.
    offset = 0
    for tensor in body.initializer:
        raw = tensor.raw_data
        if tensor.data_type != onnx.TensorProto.INT8 or len(raw) < 1024:
            continue
        start = source.index(raw, offset)
        offset = start + len(raw)
        set_external_data(tensor, location="matcher_int8.onnx", offset=start, length=len(raw))
        tensor.ClearField("raw_data")
    return model.SerializeToString(deterministic=True)


if __name__ == "__main__":
    data = android_graph((ASSETS / "matcher_int8.onnx").read_bytes())
    graph = ASSETS / "matcher_android.onnx"
    graph.write_bytes(data)
    print(hashlib.sha256(data).hexdigest(), graph.name)
