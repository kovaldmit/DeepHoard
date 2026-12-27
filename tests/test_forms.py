"""python -m unittest tests.test_forms   (needs torch; runs on the processor, no models)
Leaving out the forms that extend a shorter one changes no score, place or form of a find."""
import os
import unittest

os.environ.setdefault("DEEPHOARD_DEVICE", "cpu")
try:
    import torch
except ImportError:
    raise unittest.SkipTest("no torch")
from deephoard import v3core as V
from deephoard.ctc import viterbi_lines

ABC = " абвгдежзийклмнопрстуфхцчшщъыьэюяѣі-"
C2I = {c: i + 1 for i, c in enumerate(ABC)}
C = len(ABC) + 1
NAMES = ["Теребилович", "Маркевич", "Лотко", "Милевский", "Полонень", "Жилинский", "Шимук", "Янкович"]


def line(words, T=150, flat=False):
    """Log posteriors of a noisy line with the words written in it; whole numbers (flat) make equal scores common."""
    z = -torch.rand(T, C) * 6
    t = int(torch.randint(0, 12, (1,)))
    for w in words:
        for ch in w.lower():
            if t + 3 < T:
                z[t, C2I[ch]] = 0.5 * float(torch.rand(1) > 0.2)
                z[t + 2, 0] = 0.5
            t += 3
    z = z.round() if flat else z
    return z - z.max(-1, keepdim=True).values


def whole(Z, fs):
    """The best form of every line, as FastSearch.keyword_pass takes it: a later form must be strictly better."""
    end, a, b = viterbi_lines(Z, [V.ext_of(f, C2I) for f in fs], C, "cpu")
    out = []
    for r in range(len(Z)):
        k = 0
        for j in range(1, len(fs)):
            if end[r, j] > end[r, k]:
                k = j
        out.append((float(end[r, k]), int(a[r, k]), int(b[r, k]), fs[k]))
    return out


class Forms(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(5)

    def test_fewer_forms(self):
        for sn in NAMES:
            fs = V.forms_for(sn)
            few = V.shortest_forms(fs, C2I)
            for f in fs:  # every form is there itself or through its beginning
                self.assertTrue(any(f.startswith(g) for g in few))

        self.assertEqual(V.shortest_forms(V.forms_for("Теребилович"), C2I), ["Теребилович"])

    def test_a_form_the_alphabet_lacks_hides_nothing(self):
        self.assertEqual(V.shortest_forms(["аQ", "аQб", "ва", "ваг"], C2I), ["ва"])

    def test_whole_words(self):
        for flat in (False, True):
            for sn in NAMES:
                fs = V.forms_for(sn)
                Z = torch.stack([line([w], flat=flat) for w in fs[:6] + ["иванъ", sn + "скому"]])
                self.assertEqual(whole(Z, V.shortest_forms(fs, C2I)), whole(Z, fs))

    def test_words_broken_between_lines(self):
        hy = [C2I["-"]]
        for flat in (False, True):
            for sn in NAMES[:4]:
                fs = V.forms_for(sn)
                for f in (fs[0], fs[-1]):
                    for k in range(2, len(f) - 1, 3):
                        lps = [line(["янъ", f[:k] + "-"], T=9 + 3 * k + 14, flat=flat), line([f[k:], "сынъ"], flat=flat),
                               line(["вдова"], flat=flat)]
                        pairs = [(0, 1), (1, 2)]
                        one = [V.split_best(lps, pairs, {sn: [g]}, C2I, C, "cpu", hy).get(sn) for g in fs]
                        want = None
                        for r in one:  # every form by itself: nothing can be left out
                            if r and (want is None or r[0] > want[0]):
                                want = r
                        self.assertEqual(V.split_best(lps, pairs, {sn: fs}, C2I, C, "cpu", hy)[sn], want)


if __name__ == "__main__":
    unittest.main()
