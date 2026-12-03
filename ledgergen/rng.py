"""Seeded random helpers built only on random.Random.random().

The standard library helpers (shuffle, choice, randrange, sample) can give
different results on different Python versions, so they are not used.
"""

import random


class Rng:
    def __init__(self, seed):
        self._r = random.Random(seed)

    def random(self):
        return self._r.random()

    def randint(self, lo, hi):
        """Integer in [lo, hi], derived from a single random() call."""
        n = hi - lo + 1
        if n <= 0 or n >= 2**53:
            raise ValueError("invalid range")
        return lo + min(n - 1, int(self._r.random() * n))

    def shuffle(self, items):
        """In-place Fisher-Yates shuffle."""
        for i in range(len(items) - 1, 0, -1):
            j = self.randint(0, i)
            items[i], items[j] = items[j], items[i]

    def pick(self, items):
        return items[self.randint(0, len(items) - 1)]
