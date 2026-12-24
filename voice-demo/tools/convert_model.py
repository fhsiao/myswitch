#!/usr/bin/env python3
"""Convert an openai/whisper-* download to the format mlx-whisper reads.

    python convert_model.py SOURCE_DIR OUTPUT_DIR

SOURCE_DIR needs config.json and model.safetensors. Nothing is downloaded. The
tensors keep their values: they are renamed, and the two convolutions reordered.
"""
import json
import re
import shutil
import sys
from pathlib import Path

import mlx.core as mx
from mlx.utils import tree_flatten
from mlx_whisper.whisper import ModelDimensions, Whisper

RENAMES = [
    (r"^model\.", ""),
    (r"\.layers\.", ".blocks."),
    (r"\.self_attn_layer_norm\.", ".attn_ln."),
    (r"\.encoder_attn_layer_norm\.", ".cross_attn_ln."),
    (r"\.self_attn\.", ".attn."),
    (r"\.encoder_attn\.", ".cross_attn."),
    (r"\.q_proj\.", ".query."),
    (r"\.k_proj\.", ".key."),
    (r"\.v_proj\.", ".value."),
    (r"\.out_proj\.", ".out."),
    (r"\.fc1\.", ".mlp1."),
    (r"\.fc2\.", ".mlp2."),
    (r"\.final_layer_norm\.", ".mlp_ln."),
    (r"^encoder\.layer_norm\.", "encoder.ln_post."),
    (r"^decoder\.layer_norm\.", "decoder.ln."),
    (r"^decoder\.embed_tokens\.", "decoder.token_embedding."),
    (r"^decoder\.embed_positions\.weight$", "decoder.positional_embedding"),
]
# computed by mlx-whisper itself, or the same tensor as the token embedding
SKIP = {"model.encoder.embed_positions.weight", "proj_out.weight"}


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    src, dst = Path(sys.argv[1]).expanduser(), Path(sys.argv[2]).expanduser()
    for name in ("config.json", "model.safetensors"):
        if not (src / name).is_file():
            sys.exit("PROBLEM: %s not found" % (src / name))
    c = json.loads((src / "config.json").read_text())
    if c.get("model_type") != "whisper":
        sys.exit("PROBLEM: %s is not a Whisper model" % src)
    dims = dict(
        n_mels=c["num_mel_bins"], n_audio_ctx=c["max_source_positions"],
        n_audio_state=c["d_model"], n_audio_head=c["encoder_attention_heads"],
        n_audio_layer=c["encoder_layers"], n_vocab=c["vocab_size"],
        n_text_ctx=c["max_target_positions"], n_text_state=c["d_model"],
        n_text_head=c["decoder_attention_heads"], n_text_layer=c["decoder_layers"])

    weights = {}
    for name, value in mx.load(str(src / "model.safetensors")).items():
        if name in SKIP:
            continue
        new = name
        for pattern, repl in RENAMES:
            new = re.sub(pattern, repl, new)
        if re.search(r"\.conv[12]\.weight$", new):
            value = value.transpose(0, 2, 1)
        weights[new] = value.astype(mx.float16)

    # every tensor the model expects must be there, with the right shape
    want = {k: v.shape for k, v in tree_flatten(Whisper(ModelDimensions(**dims)).parameters())
            if not k.endswith("_positional_embedding") and k != "alignment_heads"}
    have = {k: v.shape for k, v in weights.items()}
    if want != have:
        diff = [k for k in sorted(set(want) | set(have)) if want.get(k) != have.get(k)]
        sys.exit("PROBLEM: %d tensors do not fit, for example: %s" % (len(diff), ", ".join(diff[:5])))

    tmp = dst.with_name(dst.name + ".partial")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    mx.save_safetensors(str(tmp / "weights.safetensors"), weights)
    (tmp / "config.json").write_text(json.dumps(dict(dims, model_type="whisper"), indent=2))
    shutil.rmtree(dst, ignore_errors=True)
    tmp.rename(dst)
    size = (dst / "weights.safetensors").stat().st_size / 1e9
    print("Converted %d tensors, %.2f GB: %s" % (len(weights), size, dst))


if __name__ == "__main__":
    main()
