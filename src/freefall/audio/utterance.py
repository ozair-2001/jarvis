"""What a push-to-talk recording asks for, before anything is planned.

  heard_speech(pcm, rate)   False for silence: nothing is transcribed (or sent
                            to a cloud speech service) for a recording without
                            a single loud enough moment
  clean_transcript(text)    drops the non-speech tags speech-to-text writes for
                            noise ("[BLANK_AUDIO]", "(coughing)", "[gunshot]", "♪")
  is_stop(text)             True when the whole utterance is a stop word
                            ("stop", "arrête", "توقف" ...): the session stops
                            the running task instead of starting a new one

Stop words are whole utterances only, so "stop the timer" stays a task.
  phrase_ready(text)        False for a phrase that was clearly cut short
                            ("open", "search for the"): the session waits for more
  is_yes(text), is_no(text) a bare answer to an open confirmation
  is_noise_phrase(text)     a line Whisper is known to write for noise or breath
"""

from __future__ import annotations

import re
import unicodedata

from .vad import rms_dbfs

# Quieter than this in every 30 ms window: digital or near silence. Far below
# speech from any microphone (about -40 to -15 dBFS), so a quiet speaker
# still gets through; a noisy room does too and is left to the transcript check.
SILENCE_DBFS = -55.0
_WINDOW_S = 0.03


def heard_speech(pcm: bytes, rate: int) -> bool:
    step = max(2, int(rate * _WINDOW_S) * 2)
    return any(rms_dbfs(pcm[i : i + step]) > SILENCE_DBFS for i in range(0, len(pcm), step))


# [BLANK_AUDIO], [ Silence ], (coughs), (music), *laughs*, ♪ ... ♪
_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[♪♫]+")


def clean_transcript(text: str) -> str:
    """The spoken words only; "" when the transcript holds nothing but noise tags."""
    words = _TAGS.sub(" ", text or "")
    if not any(unicodedata.category(ch)[0] in "LN" for ch in words):
        return ""
    return " ".join(words.split())


def _norm(text: str) -> str:
    """Lower case, no punctuation except ' and -, no combining marks (Arabic
    short vowels, decomposed accents), single spaces."""
    s = unicodedata.normalize("NFD", text.replace("’", "'").lower())
    s = "".join(
        " " if unicodedata.category(ch)[0] == "P" and ch not in "'-" else ch
        for ch in s
        if unicodedata.category(ch) != "Mn"
    )
    return " ".join(s.split()).strip(" '-")


_STOP_WORDS = {
    # English
    "stop",
    "stop it",
    "stop now",
    "stop that",
    "stop stop",
    "cancel",
    "cancel that",
    "cancel it",
    "abort",
    "halt",
    "never mind",
    "nevermind",
    "freeze",
    # French
    "arrête",
    "arrete",
    "arrêtez",
    "arretez",
    "arrête-toi",
    "arrête toi",
    "arrête ça",
    "stoppe",
    "annule",
    "annuler",
    # Spanish, Portuguese
    "para",
    "pare",
    "detente",
    "alto",
    "cancela",
    "basta",
    "parar",
    # German
    "stopp",
    "abbrechen",
    "aufhören",
    "hör auf",
    # Arabic (with and without the article and hamza forms)
    "توقف",
    "وقف",
    "قف",
    "أوقف",
    "اوقف",
    "كفى",
    "إلغاء",
    "الغاء",
    "ألغ",
    "الغ",
    # Hindi, Chinese, Japanese, Korean, Russian
    "रुको",
    "बंद करो",
    "रुक जाओ",
    "停",
    "停止",
    "停下",
    "别动",
    "取消",
    "止めて",
    "やめて",
    "ストップ",
    "止まれ",
    "멈춰",
    "그만",
    "정지",
    "стоп",
    "остановись",
    "хватит",
    "отмена",
}
_STOP_WORDS = {_norm(w) for w in _STOP_WORDS}
_POLITE = r"hey|ok|okay|please|freefall|s'il te plait|por favor|bitte|من فضلك"
_LEAD = re.compile(rf"^(?:(?:{_POLITE})\s+)+")
_TRAIL = re.compile(rf"(?:\s+(?:{_POLITE}))+$")


def is_stop(text: str) -> bool:
    s = _norm(clean_transcript(text))
    s = _TRAIL.sub("", _LEAD.sub("", s)).strip()
    if s in _STOP_WORDS:
        return True
    # "stop, stop" / "arrête arrête"
    parts = s.split()
    return len(parts) in (2, 3) and len(set(parts)) == 1 and parts[0] in _STOP_WORDS


# Words a request never ends on: more is coming.
_DANGLING = {
    _norm(w)
    for w in (
        "a an the and or then but to in on at for of with from by into about my your this so also because "
        "that's um uh اور پھر और फिर aur phir et puis y luego und dann و ثم"
    ).split()
}


def phrase_ready(text: str) -> bool:
    """Is this phrase, said before a pause, enough to act on? Three words or
    more (or a few characters in a script without spaces) that do not trail off."""
    t = clean_transcript(text)
    if not t or t.endswith((",", "...", "…", "-", "،", "、")):
        return False
    words = _norm(t).split()
    if not words or words[-1] in _DANGLING:
        return False
    return len(words) >= 3 or any(len(w) >= 5 and unicodedata.category(w[0]) == "Lo" for w in words)


_YES = {_norm(w) for w in ("yes", "yeah", "yep", "ok", "okay", "sure", "go ahead", "do it", "haan", "ہاں", "جی", "हाँ")}
_NO = {_norm(w) for w in ("no", "nope", "don't", "do not", "no don't", "don't do it", "nahi", "نہیں", "नहीं")}


def is_yes(text: str) -> bool:
    return _norm(clean_transcript(text)) in _YES


def is_no(text: str) -> bool:
    return _norm(clean_transcript(text)) in _NO


# What Whisper writes for a breath, a click or music in an open microphone.
_NOISE_PHRASES = {
    _norm(w)
    for w in ("you", "thank you", "thanks", "bye", "thanks for watching", "thank you for watching", "please subscribe")
}


def is_noise_phrase(text: str) -> bool:
    return _norm(clean_transcript(text)) in _NOISE_PHRASES
