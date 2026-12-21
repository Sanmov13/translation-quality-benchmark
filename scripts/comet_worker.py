"""Runs only in the existing COMET environment. Result contract verified on 2.2.7."""
import argparse
import json
import math
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--batch-size', type=int, default=1)
    args = parser.parse_args()
    from huggingface_hub import snapshot_download
    from comet import load_from_checkpoint
    import torch
    # Matches the installed comet-score 2.2.7 CLI (score.py:66,165).
    torch.set_float32_matmul_precision('high')
    raw = json.loads(Path(args.input).read_text(encoding='utf-8'))
    checkpoint = Path(snapshot_download(args.model, revision=args.revision, local_files_only=True)) / 'checkpoints/model.ckpt'
    model = load_from_checkpoint(str(checkpoint), local_files_only=True)
    model.eval()
    model.half()
    model.set_embedding_cache()
    data = [{'src': r['source'], 'mt': r['hypothesis']} for r in raw]
    if model.requires_references() != bool(raw[0]['reference']):
        raise ValueError('COMET checkpoint does not match the requested reference mode')
    if model.requires_references():
        for sample,row in zip(data,raw):
            sample['ref'] = row['reference']
    # Installed COMET restores input ordering when length_batching=True.
    result = model.predict(data, batch_size=args.batch_size, gpus=0, num_workers=0)
    scores = [float(score) for score in result.scores]
    if len(scores) != len(raw) or not all(math.isfinite(v) for v in scores):
        raise ValueError('Invalid COMET segment scores')
    payload = {'scores': scores, 'system_score': float(result.system_score), 'records': raw}
    Path(args.output).write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding='utf-8')


if __name__ == '__main__':
    main()
