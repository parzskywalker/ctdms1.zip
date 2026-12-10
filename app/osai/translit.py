"""Hindi script (Devanagari) names -> English letters, and sound-alike matching against CTDMS names.

Staff type or speak names in Hindi script ("तुलसियान एजेंसीज"); CTDMS keeps them in English letters ("TULSYAN
AGENCIES"). Without this, such a name would reach the AI as written (no stand-in) and no tool could find it.
`latin()` writes the sounds in English letters; `skeleton()` keeps only the consonant sounds that both spellings
share ("tulasiyaana" and "tulsyan" -> "tlsn"); `same_word()` compares two words by those sounds.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

DEVANAGARI = re.compile(r"[ऀ-ॿ]+")

_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f", "ळ": "l",
}
_VOWEL = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o",
          "औ": "au", "ऑ": "o", "ऍ": "e"}
_SIGN = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
         "ॉ": "o", "ॅ": "e", "ं": "n", "ँ": "n", "ः": "h", "्": ""}


def latin(text: str) -> str:
    """Devanagari -> rough English letters (enough to compare names; not a spelling)."""
    out, prev_cons = [], False
    for ch in text or "":
        if ch in _CONS:
            if prev_cons:
                out.append("a")                      # the vowel a consonant carries when no sign follows
            out.append(_CONS[ch])
            prev_cons = True
        elif ch in _SIGN:
            out.append(_SIGN[ch])
            prev_cons = False
        elif ch in _VOWEL:
            if prev_cons:
                out.append("a")
            out.append(_VOWEL[ch])
            prev_cons = False
        elif ch == "़":
            continue
        else:
            out.append(ch)                            # a space or anything else ends the word: no final "a"
            prev_cons = False
    return "".join(out)


def skeleton(word: str) -> str:
    """The consonant sounds of a word in English letters, spelled the same way for both scripts."""
    w = (word or "").lower()
    w = re.sub(r"ph", "f", w)
    w = re.sub(r"(ch|sh)", "s", w)
    w = re.sub(r"c(?=[eiy])", "s", w)                # agencies -> agensies
    w = re.sub(r"g(?=[ei])", "j", w)                 # agencies -> ajensies
    w = re.sub(r"[ckq]", "k", w)
    w = re.sub(r"[zj]", "j", w)
    w = re.sub(r"(?<=.)[aeiouyhw]", "", w)           # vowels, y, h, w carry no weight
    w = re.sub(r"^[aeiouyhw]+", "", w)
    w = re.sub(r"(.)\1+", r"\1", w)                   # doubled letters
    return re.sub(r"[^a-z]", "", w)


def same_word(a: str, b: str, threshold: float = 0.75) -> bool:
    sa, sb = skeleton(a), skeleton(b)
    if not sa or not sb:
        return False
    if sa == sb:
        return True
    if len(sa) < 3 or len(sb) < 3:
        return False
    return SequenceMatcher(None, sa, sb).ratio() >= threshold


def same_name(typed: str, name: str) -> bool:
    """Every word typed (in either script) sounds like the next words of the name, and the whole name is covered."""
    t = re.findall(r"\w+", latin(typed))
    n = re.findall(r"\w+", name or "")
    return bool(t) and len(t) == len(n) and all(same_word(a, b) for a, b in zip(t, n))
