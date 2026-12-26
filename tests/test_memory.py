"""python -m unittest tests.test_memory   (needs torch; runs on the processor, no models)
A card that runs out of memory: the batch is cut in two and the numbers stay the same."""
import os
import types
import unittest

os.environ.setdefault("DEEPHOARD_DEVICE", "cpu")
try:
    import torch
except ImportError:
    raise unittest.SkipTest("no torch")
from deephoard import device as D
from deephoard.engine import Engine


class Out(dict):
    __getattr__ = dict.get


class Tok:
    def __call__(self, texts, **kw):
        n = max(map(len, texts))
        return Out(input_ids=torch.tensor([[ord(c) % 50 + 2 for c in t] + [1] * (n - len(t)) for t in texts]),
                   attention_mask=torch.tensor([[1] * len(t) + [0] * (n - len(t)) for t in texts]),
                   offset_mapping=torch.tensor([[(k, k + 1) for k in range(len(t))] + [(0, 0)] * (n - len(t)) for t in texts]))


class Model:
    """Refuses more than `room` rows, as a full card does; the answer depends on the row's own line and tokens only."""
    config = types.SimpleNamespace(decoder_start_token_id=0, pad_token_id=1)

    def __init__(self, room):
        self.room, self.seen = room, []

    def fit(self, n):
        self.seen.append(n)
        if n > self.room:
            raise torch.OutOfMemoryError("CUDA out of memory. Tried to allocate 250.00 MiB")

    def encoder(self, pixel_values):
        self.fit(len(pixel_values))
        return Out(last_hidden_state=pixel_values * 2)

    def __call__(self, encoder_outputs, decoder_input_ids):
        self.fit(len(decoder_input_ids))
        base = torch.arange(60).float() / 60
        return Out(logits=torch.sin(base * (decoder_input_ids[..., None] + encoder_outputs.last_hidden_state[:, :1, :1])))


def engine(room):
    e = Engine.__new__(Engine)
    e.model, e.tok, e.dtype = Model(room), Tok(), torch.float32
    e.enc_batch, e.dec_batch, e.tok_budget = 16, 192, 6000
    e.t_enc = e.t_dec = e.n_enc = e.n_dec = 0
    e.pixel = lambda ims: torch.stack(ims)
    return e


ITEMS = [(i % 30, "слово " * (i % 4) + "Павлюкевич", 6 * (i % 4), 6 * (i % 4) + 10) for i in range(150)]
IMS = [torch.full((1, 1), float(i)) for i in range(30)]


class Memory(unittest.TestCase):
    def test_same_numbers_in_parts(self):
        big, small = engine(10_000), engine(7)
        a, b = big.encode(IMS), small.encode(IMS)
        self.assertTrue(torch.equal(a, b))
        for x, y in zip(big.score(a, ITEMS), small.score(b, ITEMS), strict=True):
            self.assertAlmostEqual(x, y, places=4)
        self.assertLessEqual(small.enc_batch, 8)
        self.assertLess(small.tok_budget, 6000)

    def test_keeps_to_the_smaller_size(self):
        e = engine(7)
        enc = e.encode(IMS)
        e.model.seen.clear()
        e.encode(IMS)
        self.assertLessEqual(max(e.model.seen), 8)
        e.score(enc, ITEMS)
        first = len(e.model.seen)
        e.score(enc, ITEMS)
        self.assertLess(len(e.model.seen) - first, first)

    def test_enough_memory_changes_nothing(self):
        e = engine(10_000)
        e.score(e.encode(IMS), ITEMS)
        self.assertEqual((e.enc_batch, e.tok_budget), (16, 6000))

    def test_real_errors_are_raised(self):
        with self.assertRaises(torch.OutOfMemoryError):
            engine(0).encode(IMS)

        def broken(_):
            raise RuntimeError("shape mismatch")
        with self.assertRaisesRegex(RuntimeError, "shape"):
            list(D.in_parts([[1, 2]], broken))


if __name__ == "__main__":
    unittest.main()
