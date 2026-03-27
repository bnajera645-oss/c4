import asyncio
import html
import os
from dataclasses import dataclass
from typing import Any, Optional

import re
import httpx
import zuorastripe
import adyenccnauth
import payezz
import b3_marcos
import vantiv_marcos


TELEGRAM_API_URL = "https://api.telegram.org"


@dataclass
class BotConfig:
    token: str
    allowed_user_ids: set[int]
    timeout: float = 30.0


def load_dotenv_file(path: str = ".env") -> None:
    if not os.path.exists(path):
        return

    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def load_config() -> BotConfig:

    # Token inyectado directamente (NO USAR en código público)
    token = "8286031851:AAExoimH2qiVSaJnvsmCdfQTVbhJ7ECYlfc"

    raw_allowed = os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").strip()
    allowed_user_ids: set[int] = set()
    if raw_allowed:
        for item in raw_allowed.split(","):
            item = item.strip()
            if not item:
                continue
            allowed_user_ids.add(int(item))

    return BotConfig(token=token, allowed_user_ids=allowed_user_ids)


def escape(text: Any) -> str:
    return html.escape("" if text is None else str(text))


def is_allowed(config: BotConfig, user_id: Optional[int]) -> bool:
    if not config.allowed_user_ids:
        return True
    return user_id in config.allowed_user_ids


async def tg_request(
    client: httpx.AsyncClient,
    token: str,
    method: str,
    payload: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    url = f"{TELEGRAM_API_URL}/bot{token}/{method}"
    if payload is None:
        response = await client.get(url)
    else:
        response = await client.post(url, json=payload)
    try:
        data = response.json()
    except Exception:
        response.raise_for_status()
        raise

    if not data.get("ok", False):
        raise RuntimeError(f"Telegram API error in {method}: {data}")
    if response.status_code >= 400:
        response.raise_for_status()
    return data


def extract_message(update: dict[str, Any]) -> Optional[dict[str, Any]]:
    if "message" in update:
        return update["message"]
    if "edited_message" in update:
        return update["edited_message"]
    return None


async def send_message(
    client: httpx.AsyncClient,
    token: str,
    chat_id: int,
    text: str,
    *,
    parse_mode: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
) -> None:
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if reply_to_message_id is not None:
        payload["reply_to_message_id"] = reply_to_message_id
    await tg_request(client, token, "sendMessage", payload)


def process_text(text: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        return "No recibí texto."
    return f"Texto recibido: <code>{escape(cleaned)}</code>"


async def handle_command(client: httpx.AsyncClient, config: BotConfig, message: dict[str, Any]) -> None:
    chat = message.get("chat", {})
    chat_id = chat.get("id")
    user = message.get("from", {})
    user_id = user.get("id")
    text = (message.get("text") or "").strip()
    message_id = message.get("message_id")

    if chat_id is None:
        return

    if not is_allowed(config, user_id):
        await send_message(client, config.token, chat_id, "No tienes permiso para usar este bot.", reply_to_message_id=message_id)
        return

    if text.startswith("/start") or text.startswith("/help"):
        await send_message(
            client,
            config.token,
            chat_id,
            (
                "Bot activo.\n\n"
                "Comandos disponibles:\n"
                "/start - iniciar\n"
                "/help - ver ayuda\n"
                "/echo <texto> - repetir texto\n"
                "/run <texto> - ejecutar una tarea genérica\n"
            ),
            reply_to_message_id=message_id,
        )
        return

    if text.startswith("/echo"):
        payload = text[len("/echo") :].strip()
        await send_message(client, config.token, chat_id, escape(payload or "Nada para repetir."), parse_mode="HTML", reply_to_message_id=message_id)
        return

    if text.startswith("/run"):
        payload = text[len("/run") :].strip()
        result = process_text(payload)
        await send_message(client, config.token, chat_id, result, parse_mode="HTML", reply_to_message_id=message_id)
        return

    if text.startswith("/zuora"):
        # Uso: /zuora <entrada1> (cada tarjeta en una línea)
        payload = text[len("/zuora") :].strip()
        if not payload:
            await send_message(
                client,
                config.token,
                chat_id,
                "Uso: /zuora <card_number|month|year|cvv>\nEjemplo: /zuora 4242424242424242|12|2026|123\nTambién puedes enviar múltiples separando cada tarjeta en una línea (pegar varias líneas).",
                reply_to_message_id=message_id,
            )
            return

        # Separar por salto de línea
        parts = [p.strip() for p in payload.splitlines() if p.strip()]
        if not parts:
            await send_message(client, config.token, chat_id, "No se encontraron entradas válidas.", reply_to_message_id=message_id)
            return

        await send_message(client, config.token, chat_id, f"Procesando {len(parts)} entrada(s)...", reply_to_message_id=message_id)

        sem = asyncio.Semaphore(3)

        async def run_one(entry: str) -> dict:
            async with sem:
                try:
                    return await zuorastripe.process(entry)
                except Exception as e:
                    return {"status": False, "success": False, "response": str(e), "apiResponse": "Error", "gateway": "zuora"}

        if len(parts) == 1:
            out = await run_one(parts[0])
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "zuora")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            text_reply = f"{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
            return

        # Procesar y responder una por una
        for idx, entry in enumerate(parts, start=1):
            out = await run_one(entry)
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "zuora")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            show_entry = entry if len(entry) <= 40 else entry[:37] + "..."
            text_reply = f"{idx}) {escape(show_entry)}\n{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
        return

    # Comando /adyen - comportamiento idéntico a /zuora pero usando adyenccnauth.process
    if text.startswith("/adyen"):
        # Uso: /adyen <entrada1> (cada tarjeta en una línea)
        payload = text[len("/adyen") :].strip()
        if not payload:
            await send_message(
                client,
                config.token,
                chat_id,
                "Uso: /adyen <card_number|month|year|cvv>\nEjemplo: /adyen 4242424242424242|12|2026|123\nTambién puedes enviar múltiples separando cada tarjeta en una línea (pegar varias líneas).",
                reply_to_message_id=message_id,
            )
            return

        # Separar por salto de línea
        parts = [p.strip() for p in payload.splitlines() if p.strip()]
        if not parts:
            await send_message(client, config.token, chat_id, "No se encontraron entradas válidas.", reply_to_message_id=message_id)
            return

        await send_message(client, config.token, chat_id, f"Procesando {len(parts)} entrada(s)...", reply_to_message_id=message_id)

        sem = asyncio.Semaphore(3)

        async def run_one_adyen(entry: str) -> dict:
            async with sem:
                try:
                    return await adyenccnauth.process(entry)
                except Exception as e:
                    return {"status": False, "success": False, "response": str(e), "apiResponse": "Error", "gateway": "Adyen CCN"}

        if len(parts) == 1:
            out = await run_one_adyen(parts[0])
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "adyen")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            text_reply = f"{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
            return

        for idx, entry in enumerate(parts, start=1):
            out = await run_one_adyen(entry)
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "adyen")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            show_entry = entry if len(entry) <= 40 else entry[:37] + "..."
            text_reply = f"{idx}) {escape(show_entry)}\n{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
        return

    # Comando /b3 - comportamiento idéntico a /zuora pero usando b3_marcos.process
    if text.startswith("/b3"):
        # Uso: /b3 <entrada1> (cada tarjeta en una línea)
        payload = text[len("/b3") :].strip()
        if not payload:
            await send_message(
                client,
                config.token,
                chat_id,
                "Uso: /b3 <card_number|month|year|cvv>\nEjemplo: /b3 4242424242424242|12|2026|123\nTambién puedes enviar múltiples separando cada tarjeta en una línea (pegar varias líneas).",
                reply_to_message_id=message_id,
            )
            return

        # Separar por salto de línea
        parts = [p.strip() for p in payload.splitlines() if p.strip()]
        if not parts:
            await send_message(client, config.token, chat_id, "No se encontraron entradas válidas.", reply_to_message_id=message_id)
            return

        await send_message(client, config.token, chat_id, f"Procesando {len(parts)} entrada(s)...", reply_to_message_id=message_id)

        sem = asyncio.Semaphore(3)

        async def run_one_b3(entry: str) -> dict:
            async with sem:
                try:
                    return await b3_marcos.process(entry)
                except Exception as e:
                    return {"status": False, "success": False, "response": str(e), "apiResponse": "Error", "gateway": "B3"}

        if len(parts) == 1:
            out = await run_one_b3(parts[0])
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "b3")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            text_reply = f"{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
            return

        for idx, entry in enumerate(parts, start=1):
            out = await run_one_b3(entry)
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "b3")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            show_entry = entry if len(entry) <= 40 else entry[:37] + "..."
            text_reply = f"{idx}) {escape(show_entry)}\n{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
        return

    # Comando /va - comportamiento idéntico a /b3 pero usando vantiv_marcos.process
    if text.startswith("/va"):
        # Uso: /va <entrada1> (cada tarjeta en una línea)
        payload = text[len("/va") :].strip()
        if not payload:
            await send_message(
                client,
                config.token,
                chat_id,
                "Uso: /va <card_number|month|year|cvv>\nEjemplo: /va 4242424242424242|12|2026|123\nTambién puedes enviar múltiples separando cada tarjeta en una línea (pegar varias líneas).",
                reply_to_message_id=message_id,
            )
            return

        # Separar por salto de línea
        parts = [p.strip() for p in payload.splitlines() if p.strip()]
        if not parts:
            await send_message(client, config.token, chat_id, "No se encontraron entradas válidas.", reply_to_message_id=message_id)
            return

        await send_message(client, config.token, chat_id, f"Procesando {len(parts)} entrada(s)...", reply_to_message_id=message_id)

        sem = asyncio.Semaphore(3)

        async def run_one_va(entry: str) -> dict:
            async with sem:
                try:
                    return await vantiv_marcos.process(entry)
                except Exception as e:
                    return {"status": False, "success": False, "response": str(e), "apiResponse": "Error", "gateway": "Vantiv"}

        if len(parts) == 1:
            out = await run_one_va(parts[0])
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "vantiv")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            text_reply = f"{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
            return

        for idx, entry in enumerate(parts, start=1):
            out = await run_one_va(entry)
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "vantiv")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            show_entry = entry if len(entry) <= 40 else entry[:37] + "..."
            text_reply = f"{idx}) {escape(show_entry)}\n{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
        return

    # Comando /payezz - igual que /zuora pero usando payezz.process (síncrono -> ejecutar en executor)
    if text.startswith("/payezz"):
        payload = text[len("/payezz") :].strip()
        if not payload:
            await send_message(
                client,
                config.token,
                chat_id,
                "Uso: /payezz <card_number|month|year|cvv>\nEjemplo: /payezz 4242424242424242|12|2026|123\nTambién puedes enviar múltiples separando cada tarjeta en una línea (pegar varias líneas).",
                reply_to_message_id=message_id,
            )
            return

        parts = [p.strip() for p in payload.splitlines() if p.strip()]
        if not parts:
            await send_message(client, config.token, chat_id, "No se encontraron entradas válidas.", reply_to_message_id=message_id)
            return

        await send_message(client, config.token, chat_id, f"Procesando {len(parts)} entrada(s)...", reply_to_message_id=message_id)

        sem = asyncio.Semaphore(3)

        async def run_one_payezz(entry: str) -> dict:
            async with sem:
                loop = asyncio.get_event_loop()
                try:
                    return await loop.run_in_executor(None, payezz.process, entry)
                except Exception as e:
                    return {"status": False, "success": False, "response": str(e), "apiResponse": "Error", "gateway": "Payezz Charge"}

        if len(parts) == 1:
            out = await run_one_payezz(parts[0])
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "payezz")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            text_reply = f"{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
            return

        for idx, entry in enumerate(parts, start=1):
            out = await run_one_payezz(entry)
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "payezz")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            show_entry = entry if len(entry) <= 40 else entry[:37] + "..."
            text_reply = f"{idx}) {escape(show_entry)}\n{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
        return

    # Comando /vanvit - usa el wrapper vanvit_marcos (se espera una función async process)
    if text.startswith("/vanvit"):
        payload = text[len("/vanvit") :].strip()
        if not payload:
            await send_message(
                client,
                config.token,
                chat_id,
                "Uso: /vanvit <card_number|month|year|cvv>\nEjemplo: /vanvit 4242424242424242|12|2026|123\nTambién puedes enviar múltiples separando cada tarjeta en una línea (pegar varias líneas).",
                reply_to_message_id=message_id,
            )
            return

        parts = [p.strip() for p in payload.splitlines() if p.strip()]
        if not parts:
            await send_message(client, config.token, chat_id, "No se encontraron entradas válidas.", reply_to_message_id=message_id)
            return

        await send_message(client, config.token, chat_id, f"Procesando {len(parts)} entrada(s)...", reply_to_message_id=message_id)

        sem = asyncio.Semaphore(3)

        async def run_one_vanvit(entry: str) -> dict:
            async with sem:
                try:
                    return await vanvit_marcos.process(entry)
                except Exception as e:
                    return {"status": False, "success": False, "response": str(e), "apiResponse": "Error", "gateway": "VanTiv"}

        if len(parts) == 1:
            out = await run_one_vanvit(parts[0])
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "vanvit")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            text_reply = f"{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
            return

        for idx, entry in enumerate(parts, start=1):
            out = await run_one_vanvit(entry)
            api = out.get("apiResponse", "")
            resp = out.get("response", "")
            time_taken = out.get("time", "?")
            gateway = out.get("gateway", "vanvit")
            success = out.get("success", False)
            emoji = "✅" if success else "❌"
            show_entry = entry if len(entry) <= 40 else entry[:37] + "..."
            text_reply = f"{idx}) {escape(show_entry)}\n{emoji} {escape(api)}\n{escape(resp)}\nGateway: {escape(gateway)}\nTiempo: {escape(time_taken)}s"
            await send_message(client, config.token, chat_id, text_reply, parse_mode="HTML", reply_to_message_id=message_id)
        return

    if text:
        await send_message(client, config.token, chat_id, "Escribe /help para ver los comandos disponibles.", reply_to_message_id=message_id)


async def poll_updates(config: BotConfig) -> None:
    offset = 0
    limits = httpx.Limits(max_connections=5, max_keepalive_connections=2)
    timeout = httpx.Timeout(35.0, connect=10.0)

    async with httpx.AsyncClient(timeout=timeout, limits=limits) as client:
        me = await tg_request(client, config.token, "getMe")
        username = me.get("result", {}).get("username", "bot")
        print(f"Bot iniciado como @{username}")

        while True:
            try:
                data = await tg_request(
                    client,
                    config.token,
                    "getUpdates",
                    {
                        "offset": offset,
                        "timeout": 30,
                        "allowed_updates": ["message", "edited_message"],
                    },
                )
                updates = data.get("result", [])
                for update in updates:
                    offset = max(offset, int(update["update_id"]) + 1)
                    message = extract_message(update)
                    if message is None:
                        continue
                    await handle_command(client, config, message)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[warn] {exc}")
                await asyncio.sleep(2.0)


def main() -> None:
    config = load_config()
    asyncio.run(poll_updates(config))


if __name__ == "__main__":
    main()
