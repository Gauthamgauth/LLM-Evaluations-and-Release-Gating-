"""Score a model's answer against the reference answer.

Rules (score is 1.0 or 0.0):
  exact    - the cleaned answer equals the cleaned reference      ("Canberra" == "canberra.")
  numeric  - both are numbers with the same value                 ("36.0" == "36")
  contains - the reference appears as a whole word in the answer  ("The answer is 391" contains "391")
"""
import re


def normalize(text):
    """Lowercase, trim, and remove formatting that shouldn't affect correctness."""
    text = (text or "").strip().lower()
    # LaTeX: \(\frac{2}{3}\) -> 2/3
    text = re.sub(r"\\d?frac\{([^{}]*)\}\{([^{}]*)\}", r"\1/\2", text)
    text = re.sub(r"\\[()\[\]]", "", text)
    text = text.replace("$", "").replace("`", "").replace("*", "")
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)  # 20,100 -> 20100
    text = re.sub(r"\s+", " ", text)
    return text.strip().rstrip(".").strip()


def _as_number(text):
    try:
        return float(text)
    except ValueError:
        return None


def score_answer(output, reference):
    """Return (score, breakdown). breakdown says which rule matched."""
    out, ref = normalize(output), normalize(reference)

    if not ref:
        return 0.0, {"method": "no_reference"}
    if not out:
        return 0.0, {"method": "empty_output"}

    if out == ref:
        return 1.0, {"method": "exact"}

    out_num, ref_num = _as_number(out), _as_number(ref)
    if out_num is not None and ref_num is not None and abs(out_num - ref_num) < 1e-9:
        return 1.0, {"method": "numeric"}

    # Whole-word match, so "5" matches "5 minutes" but not "15" or "0.5"
    pattern = r"(?<![\w.])" + re.escape(ref) + r"(?!\w)"
    if re.search(pattern, out):
        return 1.0, {"method": "contains"}

    return 0.0, {"method": "no_match"}
