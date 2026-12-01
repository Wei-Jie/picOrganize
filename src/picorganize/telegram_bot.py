"""Telegram 雙向互動機器人（支援選單按鈕切換模式）：
- 模式 A（📸 傳照片寫貼文模式）：直接在 Telegram 傳 1~10 張照片與備註，自動呼叫 Gemini 依個人文風產出 IG/FB/Threads 貼文，並提供內嵌按鈕一鍵單獨輸出純文字方便手機長按複製。
- 模式 B（🤖 遙控 AI 助理模式）：在 Telegram 輸入需求或修改指令，直接喚醒電腦端的 Antigravity AI 助理處理並回報結果。
"""

from __future__ import annotations

import base64
import io
import json
import time
from pathlib import Path

import requests
import urllib3
from PIL import Image

from .captions import load_style_profile
from .config import AppConfig, load_config, load_secrets, project_root

urllib3.disable_warnings()

API_BASE = "https://api.telegram.org/bot{token}/{method}"
FILE_BASE = "https://api.telegram.org/file/bot{token}/{file_path}"

# 底部常駐選單按鈕（ReplyKeyboardMarkup）
MAIN_REPLY_KEYBOARD = {
    "keyboard": [
        [{"text": "💡 聊聊新 Idea / 記靈感"}, {"text": "🤖 遙控 AI 助理模式"}],
        [{"text": "📸 傳照片寫貼文模式"}, {"text": "✨ 立即產出貼文"}],
        [{"text": "📋 查看靈感筆記本"}, {"text": "🌐 線上工作台網址"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}
GLOBAL_IDEAS_PATH = Path.home() / ".gemini" / "config" / "skills" / "telegram-bridge" / "ideas_inbox.md"


def _tg_call(token: str, method: str, payload: dict | None = None, timeout: int = 35) -> dict:
    url = API_BASE.format(token=token, method=method)
    resp = requests.post(url, json=payload or {}, timeout=timeout, verify=False)
    resp.raise_for_status()
    return resp.json()


def _send_msg(
    token: str,
    chat_id: str,
    text: str,
    reply_markup: dict | None = None,
) -> None:
    payload: dict = {"chat_id": chat_id, "text": text}
    payload["reply_markup"] = reply_markup if reply_markup is not None else MAIN_REPLY_KEYBOARD
    _tg_call(token, "sendMessage", payload, timeout=20)


def _download_tg_photo_as_b64(token: str, file_id: str, max_side: int = 384) -> str:
    info = _tg_call(token, "getFile", {"file_id": file_id}, timeout=20)
    file_path = (info.get("result") or {}).get("file_path")
    if not file_path:
        raise RuntimeError("無法取得 Telegram 檔案路徑")
    url = FILE_BASE.format(token=token, file_path=file_path)
    raw = requests.get(url, timeout=25, verify=False).content
    with Image.open(io.BytesIO(raw)) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=82)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _generate_captions_from_inbox(
    cfg: AppConfig,
    api_key: str,
    photos_b64: list[str],
    note: str,
    root: Path,
) -> dict:
    style = load_style_profile(cfg, root)
    persona = style.get("persona") or {}
    vocab = style.get("vocabulary_guidelines") or {}
    examples = style.get("few_shot_examples") or []

    prompt = (
        "你是個人風格社群寫手。請根據使用者剛從手機 Telegram 傳來的照片與備註，"
        "對齊以下個人風格參照檔，撰寫 3 個版本（narrative 敘事生活版 / short 精簡短版 / humor 幽默自嘲版）"
        "× 3 個平台（fb / ig / threads）的繁體中文台灣用語貼文。\n\n"
        f"【使用者補充備註】：{note or '（無文字備註，請直接觀察照片畫面細節發揮）'}\n"
        f"【語調與人設】：{persona.get('tone', '')}\n"
        f"【偏好慣用詞】：{vocab.get('preferred_terms', [])}\n"
        f"【嚴格禁用詞】：{vocab.get('forbidden_phrases', [])}\n"
        f"【真實貼文範例（只學語氣與節奏，切勿照抄無關主題）】：\n"
        f"{json.dumps(examples, ensure_ascii=False)}\n\n"
        "【強制規定】：\n"
        "1. 照片裡拍什麼就寫什麼（例如美食、餐廳、聚餐、街景、旅遊、日常小物等）。\n"
        "2. 每一篇貼文（fb、ig、threads）都必須自然穿插 3～5 個貼合畫面與語氣的 Emoji 表情符號（如 😛、😂、😅、✨、☀️、🙌、🍽️、🤣）！\n"
        "3. 請嚴格只回傳 JSON：\n"
        '{"narrative":{"fb":"...","ig":"...","threads":"..."},'
        '"short":{"fb":"...","ig":"...","threads":"..."},'
        '"humor":{"fb":"...","ig":"...","threads":"..."}}'
    )

    parts: list[dict] = [{"text": prompt}]
    for idx, b64 in enumerate(photos_b64[:10], start=1):
        parts.append({"text": f"第 {idx} 張照片："})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})

    models = ["gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-3.5-flash"]
    last_err = ""
    for m_name in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={api_key}"
        resp = requests.post(
            url,
            json={
                "contents": [{"parts": parts}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "thinkingConfig": {"thinkingLevel": "LOW"},
                },
            },
            timeout=35,
            verify=False,
        )
        if resp.status_code == 200:
            data = resp.json()
            candidates = data.get("candidates") or []
            if candidates:
                res_parts = (candidates[0].get("content") or {}).get("parts") or []
                raw_text = next((p.get("text", "") for p in res_parts if "text" in p), "{}")
                return json.loads(raw_text)
        last_err = f"{m_name}: HTTP {resp.status_code}"
    raise RuntimeError(f"Gemini API 失敗 ({last_err})")


def _caption_inline_kb(active_var: str = "narrative") -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "📸 單獨傳 IG 版 (好複製)", "callback_data": f"copy:{active_var}:ig"},
                {"text": "📘 單獨傳 FB 版", "callback_data": f"copy:{active_var}:fb"},
                {"text": "🧵 單獨傳 Threads 版", "callback_data": f"copy:{active_var}:threads"},
            ],
            [
                {"text": ("✅ " if active_var == "narrative" else "") + "😊 敘事生活版", "callback_data": "var:narrative"},
                {"text": ("✅ " if active_var == "short" else "") + "✂️ 精簡短版", "callback_data": "var:short"},
                {"text": ("✅ " if active_var == "humor" else "") + "😂 幽默自嘲版", "callback_data": "var:humor"},
            ],
        ]
    }


def _format_summary_text(captions: dict, var_key: str, photo_count: int, note: str) -> str:
    label_map = {"narrative": "😊 敘事生活版", "short": "✂️ 精簡短版", "humor": "😂 幽默自嘲版"}
    v = captions.get(var_key) or captions.get("narrative") or {}
    return (
        f"✨ 已根據 {photo_count} 張照片與備註「{note or '自動看圖'}」產出貼文！\n"
        f"目前顯示：【{label_map.get(var_key, var_key)}】\n"
        f"（👇 點下方按鈕可切換版本，或點「單獨傳 XX 版」即可在手機長按一鍵複製全文）\n"
        f"━━━━━━━━━━━━━━\n"
        f"📸 【Instagram】：\n{v.get('ig', '')}\n\n"
        f"📘 【Facebook】：\n{v.get('fb', '')}\n\n"
        f"🧵 【Threads】：\n{v.get('threads', '')}"
    )


def _load_bot_state(state_path: Path) -> dict:
    if state_path.exists():
        try:
            return json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "offset": 0,
        "mode": "photo",  # 'photo' | 'agent'
        "photos_b64": [],
        "note": "",
        "last_captions": {},
        "active_var": "narrative",
    }


def _save_bot_state(state_path: Path, state: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def run_telegram_bot_loop(
    send_welcome: bool = True,
    wake_on_agent_task: bool = False,
    root: Path | None = None,
) -> dict | None:
    """啟動 Telegram 雙向互動監聽迴圈。
    若 `wake_on_agent_task=True`，當使用者在「🤖 遙控 AI 助理模式」傳送指令時，會回傳該指令並結束迴圈以喚醒 Antigravity。
    """
    base = root or project_root()
    cfg = load_config(base)
    secrets = load_secrets(base)
    token = secrets.telegram_bot_token.strip()
    target_chat_id = secrets.telegram_chat_id.strip()
    if not token or not target_chat_id:
        raise RuntimeError("尚未設定 TELEGRAM_BOT_TOKEN 或 TELEGRAM_CHAT_ID")

    inbox_dir = base / "trips" / "_telegram_inbox"
    state_path = inbox_dir / "bot_state.json"
    state = _load_bot_state(state_path)

    # 先把舊的未讀佇列清到最新（若是初次啟動）
    if state.get("offset", 0) == 0:
        try:
            init_up = _tg_call(token, "getUpdates", {"timeout": 1}, timeout=10).get("result") or []
            if init_up:
                state["offset"] = init_up[-1]["update_id"] + 1
                _save_bot_state(state_path, state)
        except Exception:
            pass

    if send_welcome:
        mode_label = "📸 傳照片寫貼文模式" if state.get("mode") == "photo" else "🤖 遙控 AI 助理模式"
        _send_msg(
            token,
            target_chat_id,
            (
                "👋 嗨！你的 picOrganize 雙向互動選單已經啟動囉！\n\n"
                f"📌 目前模式：【{mode_label}】\n\n"
                "請直接點擊輸入框下方的 **選單按鈕** 控制我要做什麼：\n"
                "1️⃣ **📸 傳照片寫貼文模式**：直接傳 1～10 張照片給我（可附帶一句話，或傳完照片按「✨ 立即產出貼文」），我會立刻用你的 Blogger 文風寫好 IG / FB / Threads 貼文回傳給你！\n"
                "2️⃣ **🤖 遙控 AI 助理模式**：點這個按鈕後，你在這裡打的任何字都會直接傳給電腦端的 Antigravity 助理幫你改程式或回答問題！"
            ),
        )

    while True:
        try:
            res = _tg_call(
                token,
                "getUpdates",
                {"offset": state.get("offset", 0), "timeout": 20},
                timeout=30,
            )
            updates = res.get("result") or []
        except Exception:
            time.sleep(2)
            continue

        for up in updates:
            state["offset"] = up["update_id"] + 1
            _save_bot_state(state_path, state)

            # 1. 處理內嵌按鈕點擊（CallbackQuery：切換版本或單獨輸出純文字複製）
            cb = up.get("callback_query")
            if cb:
                cb_id = cb.get("id")
                data = cb.get("data") or ""
                msg_obj = cb.get("message") or {}
                chat_id = str((msg_obj.get("chat") or {}).get("id") or target_chat_id)
                try:
                    _tg_call(token, "answerCallbackQuery", {"callback_query_id": cb_id}, timeout=10)
                except Exception:
                    pass

                captions = state.get("last_captions") or {}
                if data.startswith("var:") and captions:
                    new_var = data.split(":", 1)[1]
                    state["active_var"] = new_var
                    _save_bot_state(state_path, state)
                    try:
                        _tg_call(
                            token,
                            "editMessageText",
                            {
                                "chat_id": chat_id,
                                "message_id": msg_obj.get("message_id"),
                                "text": _format_summary_text(
                                    captions,
                                    new_var,
                                    len(state.get("photos_b64") or []),
                                    state.get("note") or "",
                                ),
                                "reply_markup": _caption_inline_kb(new_var),
                            },
                            timeout=15,
                        )
                    except Exception:
                        pass
                elif data.startswith("copy:") and captions:
                    _, v_key, plat = data.split(":", 2)
                    text_out = ((captions.get(v_key) or {}).get(plat) or "").strip()
                    if text_out:
                        # 單獨傳送一則純文字，讓使用者在手機長按即可 100% 乾淨複製！
                        _send_msg(token, chat_id, text_out)
                continue

            # 2. 處理一般訊息與底部選單按鈕
            msg = up.get("message") or up.get("edited_message")
            if not msg:
                continue
            chat_id = str((msg.get("chat") or {}).get("id") or "")
            if chat_id != target_chat_id:
                continue

            text = (msg.get("text") or msg.get("caption") or "").strip()

            # 檢查是否收到照片（Photo 或 Image Document）
            file_id = None
            if msg.get("photo"):
                file_id = msg["photo"][-1].get("file_id")
            elif msg.get("document") and str((msg["document"].get("mime_type") or "")).startswith("image/"):
                file_id = msg["document"].get("file_id")

            if file_id:
                try:
                    b64 = _download_tg_photo_as_b64(token, file_id)
                    photos_list = list(state.get("photos_b64") or [])
                    photos_list.append(b64)
                    state["photos_b64"] = photos_list[-12:]
                    if text:
                        state["note"] = text
                    _save_bot_state(state_path, state)
                    try:
                        import base64
                        (inbox_dir / "latest_photo.jpg").write_bytes(base64.b64decode(b64))
                    except Exception:
                        pass

                    # 若目前處於「🤖 遙控 AI 助理模式」
                    if state.get("mode") == "agent":
                        if text:
                            task_payload = {
                                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                                "text": text,
                                "mode": "agent",
                                "has_photo": True,
                            }
                            (inbox_dir / "pending_agent_task.json").write_text(
                                json.dumps(task_payload, ensure_ascii=False, indent=2),
                                encoding="utf-8",
                            )
                            _send_msg(
                                token,
                                chat_id,
                                f"🤖📸 **已收到你的圖片與遙控指令**：\n「{text}」\n\n⏳ 正在喚醒電腦端的 Antigravity 助理執行，完成後會立刻回報你！",
                            )
                            if wake_on_agent_task:
                                print(f"[TELEGRAM_AGENT_TASK] [附圖] {text}", flush=True)
                                return task_payload
                        else:
                            _send_msg(
                                token,
                                chat_id,
                                "🤖📸 已收到圖片！請接著直接打字告訴 AI 助理你想對這張圖片做什麼（例如：「幫我做成寶可夢手機桌布」）。",
                            )
                        continue

                    # 若在「📸 傳照片寫貼文模式」下傳照片時同時附帶了文字說明，直接自動幫他產出貼文！
                    if text:
                        _send_msg(
                            token,
                            chat_id,
                            f"📸 已收到第 {len(state['photos_b64'])} 張照片與備註「{text}」！\n⏳ 正在用你的個人文風撰寫 IG / FB / Threads 貼文（約 3 秒）...",
                        )
                        caps = _generate_captions_from_inbox(
                            cfg,
                            secrets.gemini_api_key,
                            state["photos_b64"],
                            state["note"],
                            base,
                        )
                        state["last_captions"] = caps
                        state["active_var"] = "narrative"
                        _save_bot_state(state_path, state)
                        _send_msg(
                            token,
                            chat_id,
                            _format_summary_text(caps, "narrative", len(state["photos_b64"]), state["note"]),
                            reply_markup=_caption_inline_kb("narrative"),
                        )
                    else:
                        _send_msg(
                            token,
                            chat_id,
                            f"📥 已收進暫存相簿（目前累積 {len(state['photos_b64'])} 張）！\n"
                            "• 你可以繼續傳更多張照片\n"
                            "• 或直接打字輸入一句「地點／美食／心情備註」立即產出貼文\n"
                            "• 或點下方選單的 **「✨ 立即產出貼文」**！",
                        )
                except Exception as exc:
                    _send_msg(token, chat_id, f"⚠️ 處理照片時發生錯誤：{exc}")
                continue

            if not text:
                continue

            # 選單按鈕指令判斷
            if text in ("/start", "/menu", "選單"):
                _send_msg(
                    token,
                    chat_id,
                    "請點選下方按鈕選擇模式：\n"
                    "• **📸 傳照片寫貼文模式**：傳照片＋打一句備註，自動產出三平台貼文\n"
                    "• **🤖 遙控 AI 助理模式**：打字直接交代電腦端的 Antigravity 助理做事",
                )
                continue

            if text == "💡 聊聊新 Idea / 記靈感":
                state["mode"] = "idea"
                _save_bot_state(state_path, state)
                _send_msg(
                    token,
                    chat_id,
                    "💡 已切換為 **【聊聊新 Idea / 記靈感模式】**！\n"
                    "突然想到什麼好點子、新專案構想或功能靈感，直接打字傳給我：\n"
                    "1. 我會立刻跟你腦力激盪、給出可行性與架構建議\n"
                    "2. 自動幫你收錄進電腦的全域靈感筆記本（任何專案皆可讀取）！",
                )
                continue

            if text == "📋 查看靈感筆記本":
                if GLOBAL_IDEAS_PATH.exists():
                    content = GLOBAL_IDEAS_PATH.read_text(encoding="utf-8")[-1500:]
                    _send_msg(token, chat_id, f"📋 **近期收錄的靈感筆記**：\n\n{content}")
                else:
                    _send_msg(token, chat_id, "📋 目前靈感筆記本還是空的喔！點「💡 聊聊新 Idea / 記靈感」後隨手傳一句點子給我吧！")
                continue

            if text == "📸 傳照片寫貼文模式":
                state["mode"] = "photo"
                _save_bot_state(state_path, state)
                _send_msg(
                    token,
                    chat_id,
                    "✅ 已切換為 **【📸 傳照片寫貼文模式】**！\n"
                    "現在請直接從手機相簿選 1～10 張照片傳給我，並輸入一句備註（或按「✨ 立即產出貼文」），我就會幫你寫好 FB / IG / Threads 貼文！",
                )
                continue

            if text == "🤖 遙控 AI 助理模式":
                state["mode"] = "agent"
                _save_bot_state(state_path, state)
                _send_msg(
                    token,
                    chat_id,
                    "✅ 已切換為 **【🤖 遙控 AI 助理模式】**！\n"
                    "現在你在這裡打的任何文字（例如：「幫我把網頁某個地方改掉」、「幫我檢查狀態」），都會直接喚醒電腦上的 Antigravity 助理執行並回報給你！",
                )
                continue

            if text == "🗑️ 清空暫存照片":
                state["photos_b64"] = []
                state["note"] = ""
                _save_bot_state(state_path, state)
                _send_msg(token, chat_id, "🗑️ 已清空 Telegram 暫存照片與備註！可以傳新的一批照片囉。")
                continue

            if text == "🌐 線上工作台網址":
                _send_msg(
                    token,
                    chat_id,
                    "🌐 **picOrganize 線上全景暗房工作台**：\nhttps://wei-jie.github.io/picOrganize/?v=14",
                )
                continue

            if text == "📊 查看目前狀態":
                mode_str = "📸 傳照片寫貼文模式" if state.get("mode") == "photo" else "🤖 遙控 AI 助理模式"
                cnt = len(state.get("photos_b64") or [])
                note_str = state.get("note") or "（尚未填寫）"
                _send_msg(
                    token,
                    chat_id,
                    f"📊 **目前狀態**：\n"
                    f"• 互動模式：{mode_str}\n"
                    f"• 已暫存照片：{cnt} 張\n"
                    f"• 目前備註：{note_str}\n"
                    f"• 線上版網址：https://wei-jie.github.io/picOrganize/?v=14",
                )
                continue

            if text == "✨ 立即產出貼文":
                photos_list = state.get("photos_b64") or []
                if not photos_list:
                    _send_msg(token, chat_id, "⚠️ 目前還沒有暫存照片喔！請先傳 1～10 張照片給我，或直接輸入一段主題文字。")
                    continue
                _send_msg(token, chat_id, f"⏳ 正在根據已收到的 {len(photos_list)} 張照片撰寫個人風格貼文（約 3 秒）...")
                try:
                    caps = _generate_captions_from_inbox(
                        cfg,
                        secrets.gemini_api_key,
                        photos_list,
                        state.get("note") or "",
                        base,
                    )
                    state["last_captions"] = caps
                    state["active_var"] = "narrative"
                    _save_bot_state(state_path, state)
                    _send_msg(
                        token,
                        chat_id,
                        _format_summary_text(caps, "narrative", len(photos_list), state.get("note") or ""),
                        reply_markup=_caption_inline_kb("narrative"),
                    )
                except Exception as exc:
                    _send_msg(token, chat_id, f"⚠️ 產出貼文失敗：{exc}")
                continue

            # 一般文字訊息：根據目前模式（idea / agent / photo）處理
            if state.get("mode") == "idea":
                from datetime import datetime
                prompt = (
                    "你是使用者的隨身產品技術合夥人與創意大腦（請用繁體中文台灣用語回應，語氣親切有條理）。\n"
                    f"使用者剛剛在手機 Telegram 上突然想到一個新點子（Idea）或問題跟你討論：\n「{text}」\n\n"
                    "請給出具體、有啟發性的回饋（核心亮點、怎麼快速做出 MVP、需要注意的細節，並反問一個能幫他把點子想得更清楚的問題，250 字內方便手機閱讀）。"
                )
                reply = "已幫你把這個點子記下來囉！"
                for m_name in ["gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-3.5-flash"]:
                    r_gem = requests.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={secrets.gemini_api_key}",
                        json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"thinkingConfig": {"thinkingLevel": "LOW"}}},
                        timeout=25,
                        verify=False,
                    )
                    if r_gem.status_code == 200:
                        cands = r_gem.json().get("candidates") or []
                        if cands:
                            parts_out = (cands[0].get("content") or {}).get("parts") or []
                            reply = next((p.get("text", "") for p in parts_out if "text" in p), reply).strip()
                            break
                GLOBAL_IDEAS_PATH.parent.mkdir(parents=True, exist_ok=True)
                if not GLOBAL_IDEAS_PATH.exists():
                    GLOBAL_IDEAS_PATH.write_text("# 💡 隨身靈感與新點子筆記本 (Telegram Ideas Inbox)\n\n", encoding="utf-8")
                with GLOBAL_IDEAS_PATH.open("a", encoding="utf-8") as f:
                    f.write(f"## 📌 {datetime.now().strftime('%Y-%m-%d %H:%M')}｜{text[:40]}\n- **原始想法**：{text}\n- **AI 構思回饋**：\n{reply}\n\n---\n\n")
                _send_msg(token, chat_id, f"💡 **靈感腦力激盪（已自動收錄進電腦全域靈感筆記本 📝）**：\n\n{reply}")
                if wake_on_agent_task:
                    print(f"[TELEGRAM_IDEA] {text}", flush=True)
                    return {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "text": text, "mode": "idea"}
                continue

            if state.get("mode") == "agent" or text.startswith("/ai "):
                clean_req = text[4:].strip() if text.startswith("/ai ") else text
                task_payload = {
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "text": clean_req,
                    "mode": "agent",
                }
                (inbox_dir / "pending_agent_task.json").write_text(
                    json.dumps(task_payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                _send_msg(
                    token,
                    chat_id,
                    f"🤖 **已收到你的遙控指令**：\n「{clean_req}」\n\n⏳ 正在喚醒電腦端的 Antigravity 助理執行，完成後會立刻在這裡回報你！",
                )
                if wake_on_agent_task:
                    print(f"[TELEGRAM_AGENT_TASK] {clean_req}", flush=True)
                    return task_payload
            else:
                # 在「📸 傳照片寫貼文模式」下收到文字：當作這批照片的備註並立刻產出貼文！
                state["note"] = text
                _save_bot_state(state_path, state)
                photos_list = state.get("photos_b64") or []
                _send_msg(
                    token,
                    chat_id,
                    f"✍️ 已收到備註「{text}」（搭配目前已傳的 {len(photos_list)} 張照片）！\n⏳ 正在用你的個人文風撰寫三平台貼文...",
                )
                try:
                    caps = _generate_captions_from_inbox(
                        cfg,
                        secrets.gemini_api_key,
                        photos_list,
                        text,
                        base,
                    )
                    state["last_captions"] = caps
                    state["active_var"] = "narrative"
                    _save_bot_state(state_path, state)
                    _send_msg(
                        token,
                        chat_id,
                        _format_summary_text(caps, "narrative", len(photos_list), text),
                        reply_markup=_caption_inline_kb("narrative"),
                    )
                except Exception as exc:
                    _send_msg(token, chat_id, f"⚠️ 產出貼文失敗：{exc}")
