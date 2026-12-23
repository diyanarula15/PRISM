"""Read-only catalogue retrieval. A text match never changes entity identity or rate eligibility."""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from heapq import nsmallest

from app.nlp.phonetics import damerau_levenshtein
from app.prism.normalize import fold_text


def _deletions(term: str) -> Iterator[str]:
    """One missing character also blocks transpositions without comparing every vocabulary pair."""
    yield term
    for i in range(len(term)):
        yield term[:i] + term[i + 1:]


def _grams(term: str) -> Iterator[str]:
    for i in range(len(term) - 2):
        yield term[i:i + 3]


class CatalogueSearchIndex:
    """One immutable-after-build destination/kind index. Field weights break ties within match tiers."""

    def __init__(self, fields: Iterable[tuple[str, int, str | None]]):
        self._terms: dict[str, dict[str, int]] = defaultdict(dict)
        self._names: dict[str, str] = {}
        self._grams: dict[str, set[str]] = defaultdict(set)
        self._short: dict[str, set[str]] = defaultdict(set)
        self._edits: dict[str, set[str]] = defaultdict(set)
        for entity, weight, value in fields:
            text = fold_text(value)
            if weight == 3:
                self._names[entity] = text
            for word in set(text.split()):
                posting = self._terms[word]
                posting[entity] = max(weight, posting.get(entity, 0))
        for word in self._terms:
            if word.isdecimal():
                continue
            self._short[word[:1]].add(word)
            self._short[word[:2]].add(word)
            for gram in _grams(word):
                self._grams[gram].add(word)
            if word.isalpha() and 3 <= len(word) <= 32:
                for key in _deletions(word):
                    self._edits[key].add(word)

    def _words(self, term: str) -> Iterator[tuple[str, int]]:
        if term.isdecimal():
            if term in self._terms:
                yield term, 12
            return
        if len(term) < 3:
            candidates = self._short.get(term, ())
        else:
            buckets = [self._grams.get(gram, ()) for gram in _grams(term)]
            candidates = min(buckets, key=len)
        for word in candidates:
            if term in word:
                yield word, 12 if word == term else 8 if word.startswith(term) else 4
        # Keep numeric ticket tiers, short names and supplier codes literal.
        if term.isalpha() and 4 <= len(term) <= 32:
            near = set()
            for key in _deletions(term):
                near.update(self._edits.get(key, ()))
            for word in near:
                if term not in word and damerau_levenshtein(term, word, max_dist=1) == 1:
                    yield word, 0

    def known(self, words: Iterable[str]) -> dict[str, str]:
        """Words that name something here, with the form to search for ("waterfalls" finds a "Waterfall Trail").

        Read left to right: together the kept words still match at least one entity. An empty index rules nothing out.
        """
        if not self._terms:
            return {word: word for word in words}
        kept, scope = {}, None
        for word in words:
            stems = [word[:-len(end)] for end in ("s", "es", "ing") if word.endswith(end) and len(word) - len(end) > 3]
            for form in (word, *stems):
                hits = scope
                for term in fold_text(form).split():
                    # A hit inside a word is a coincidence ("our" in "tour"): whole words, prefixes and typos count.
                    found = {entity for near, tier in self._words(term)
                             if tier > 4 or tier == 0 and form is word for entity in self._terms[near]}
                    hits = found if hits is None else hits & found
                if hits:
                    kept[word], scope = form, hits
                    break
        return kept

    def search(self, query: str, *, take: int | None = None) -> tuple[int, list[str]]:
        """Count every hit but only order the requested prefix unless SQL must filter candidates."""
        phrase = fold_text(query)
        scores = None
        for term in sorted(set(phrase.split()), key=lambda t: (-len(t), t)):
            matches = {}
            for word, tier in self._words(term):
                posting = self._terms[word]
                # Probe from the smaller side once another token has narrowed the result.
                docs = scores if scores is not None and len(scores) < len(posting) else posting
                for entity in docs:
                    if entity in posting and (scores is None or entity in scores):
                        matches[entity] = max(matches.get(entity, 0), tier + posting[entity])
            if not matches:
                return 0, []
            if scores is not None:
                for entity in matches:
                    matches[entity] += scores[entity]
            scores = matches
        if not scores:
            return 0, []
        # IDs are the final deterministic tie-breaker, independent of supplier ingestion order.
        def rank(entity):
            return self._names[entity] != phrase, -scores[entity], self._names[entity], entity

        if take is not None and take < len(scores) // 4:
            return len(scores), nsmallest(take, scores, key=rank)
        return len(scores), sorted(scores, key=rank)
