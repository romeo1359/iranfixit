def rotate_ad_sequence(request, advertisements, slot):
    """Rotate the first advertisement per browser session while preserving all ads."""
    ads = list(advertisements)
    if len(ads) < 2 or not hasattr(request, "session"):
        return ads

    signature = ",".join(str(ad.pk) for ad in ads)
    session_key = f"ifx_ad_rotation:{slot}"
    state = request.session.get(session_key) or {}
    index = 0
    if state.get("signature") == signature:
        index = (int(state.get("index", -1)) + 1) % len(ads)
    request.session[session_key] = {"signature": signature, "index": index}
    return ads[index:] + ads[:index]
