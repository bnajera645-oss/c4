import time
import asyncio
from typing import Any, Dict

async def process(text: str, retries: int = 0) -> Dict[str, Any]:
    """Wrapper that adapts `va.chk.code` to the common process(...) interface used by `bot.py`.

    Args:
        text: card string like '4242424242424242|12|2026|123'
        retries: retry counter (for internal retries)

    Returns:
        dict with keys: status, success, response, apiResponse, time, retries, gateway
    """
    start = time.time()
    try:
        # Import `va` lazily to avoid import-time failures on interpreters
        # that may not support syntax used in `va.py` when someone imports
        # this wrapper in a different Python version during tooling.
        try:
            import va as _va
        except Exception as ie:
            return {
                "status": False,
                "success": False,
                "response": f"Failed to import va module: {ie}",
                "apiResponse": "Error",
                "time": round(time.time() - start, 2),
                "retries": str(retries),
                "gateway": "Vantiv",
            }

        # va.chk.code expects (card, prox). We don't pass a proxy here.
        out = await _va.chk.code(text, None)
        total_time = out.get("time", round(time.time() - start, 2))
        message = out.get("message", "")
        status_field = out.get("status", "")

        # Determine success heuristically from va output
        success = False
        apiResponse = "Declined! ❌"

        msg_lower = (str(message) + " " + str(status_field)).lower()
        if any(k in msg_lower for k in ("approved", "charged", "insufficient funds", "card issuer declined cvv", "cvv2/cid fail")):
            success = True
            apiResponse = "Approved! ✅"

        return {
            "status": True,
            "success": success,
            "response": message,
            "apiResponse": apiResponse,
            "time": total_time,
            "retries": str(retries),
            "gateway": "Vantiv",
        }

    except Exception as exc:
        # Retry a few times like other modules
        if retries < 3:
            await asyncio.sleep(0.5)
            return await process(text, retries=retries + 1)
        return {
            "status": False,
            "success": False,
            "response": str(exc)[:200],
            "apiResponse": "Error",
            "time": round(time.time() - start, 2),
            "retries": str(retries),
            "gateway": "Vantiv",
        }
