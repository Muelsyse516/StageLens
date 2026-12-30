"""独立 OCR 环境入口。标准输入为单页 PNG，标准输出只传识别块。"""
import json
import sys


def main():
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1,
                      det_limit_side_len=1600, det_limit_type="max", text_score=0.45)
    blocks, _ = engine(sys.stdin.buffer.read())
    sys.stdout.buffer.write(json.dumps(blocks or [], ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
