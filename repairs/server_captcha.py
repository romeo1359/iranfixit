import secrets
from django.core import signing

SALT = "iranfixit.mobile-verification-captcha.v2"
_DIGIT_TRANSLATION = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def issue_captcha():
    a = secrets.randbelow(8) + 1
    b = secrets.randbelow(8) + 1
    token = signing.dumps({"answer": a + b, "nonce": secrets.token_urlsafe(8)}, salt=SALT, compress=True)
    return {"question": f"{a} + {b} = ؟", "token": token, "expires_in": 600}


def verify_captcha(token, answer, max_age=600):
    try:
        payload = signing.loads(token or "", salt=SALT, max_age=max_age)
        normalized = str(answer or "").strip().translate(_DIGIT_TRANSLATION)
        return normalized.isdigit() and int(normalized) == int(payload.get("answer"))
    except Exception:
        return False
