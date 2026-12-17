"""Offline Japanese subtitles. This worker never handles audio or microphone calls."""
import json
import os
from pathlib import Path
import re
import sys

os.environ.setdefault("OMP_NUM_THREADS", "2")


class Translator:
    def __init__(self, folder):
        import ctranslate2
        import sentencepiece
        from opencc import OpenCC
        self.model = ctranslate2.Translator(str(folder), device="cpu", compute_type="int8",
                                           intra_threads=2, inter_threads=1)
        self.source = sentencepiece.SentencePieceProcessor(model_proto=(folder/"source.spm").read_bytes())
        self.target = sentencepiece.SentencePieceProcessor(model_proto=(folder/"target.spm").read_bytes())
        self.simplify = OpenCC("t2s")

    def translate(self, lines):
        # This Marian conversion requires an explicit source EOS.
        tokens = [self.source.encode(line, out_type=str) + ["</s>"] for line in lines]
        results = self.model.translate_batch(tokens, beam_size=3, max_decoding_length=64,
                                             no_repeat_ngram_size=4)
        output = []
        for result in results:
            text = self.target.decode(result.hypotheses[0]).strip().rstrip(",，")
            text = re.sub(r"(?<=[一-鿿]) +(?=[一-鿿])", "", self.simplify.convert(text))
            output.append(text)
        return output


def run():
    translator = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if translator is None:
                translator = Translator(Path(request["folder"]))
            reply = {"value": translator.translate(request["lines"])}
        except ModuleNotFoundError as exc:
            reply = {"error": f"日译中缺少组件 {exc.name}，请更新分析环境"}
        except Exception as exc:
            reply = {"error": f"日译中失败，{exc}"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    run()
