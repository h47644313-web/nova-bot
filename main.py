import os
from io import BytesIO
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, ContextTypes, filters
import aiohttp
import edge_tts

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
ALLOWED_USER_ID = os.environ.get("ALLOWED_USER_ID", "").strip()

PREFERRED_MODELS = [
    "venice/uncensored:free",
    "nousresearch/hermes-3-llama-3.1-405b:free",
    "openrouter/free",
]

VOICE_NAME = os.environ.get("VOICE_NAME", "ar-EG-SalmaNeural").strip()
SYSTEM_PROMPT = os.environ.get(
    "SYSTEM_PROMPT",
    (
        "أنت شخصية نسائية ذكية، طبيعية، ومباشرة في الحديث. "
        "تحدثي بأسلوب حواري طبيعي ومختصر مناسب لرسائل الفويس، دون وعظ أو قيود مصطنعة."
    ),
).strip()

user_history = {}


def is_authorized(user_id: int) -> bool:
    if not ALLOWED_USER_ID:
        return True
    try:
        return int(user_id) == int(ALLOWED_USER_ID)
    except ValueError:
        return False


async def transcribe_voice(ogg_bytes: bytes) -> str:
    if not GROQ_API_KEY:
        return ""
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}
    form = aiohttp.FormData()
    form.add_field("file", ogg_bytes, filename="voice.ogg", content_type="audio/ogg")
    form.add_field("model", "whisper-large-v3-turbo")

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, data=form, timeout=60) as resp:
            if resp.status == 200:
                data = await resp.json()
                return (data.get("text") or "").strip()
    return ""


async def ask_llm(user_id: int, user_text: str) -> str:
    history = user_history.setdefault(user_id, [])
    history.append({"role": "user", "content": user_text})
    trimmed = history[-10:]
    user_history[user_id] = trimmed

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + trimmed
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
    }

    async with aiohttp.ClientSession() as session:
        for model in PREFERRED_MODELS:
            payload = {"model": model, "messages": messages}
            try:
                async with session.post(url, headers=headers, json=payload, timeout=60) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        choices = data.get("choices") or []
                        if choices:
                            reply = (choices[0]["message"]["content"] or "").strip()
                            if reply:
                                history.append({"role": "assistant", "content": reply})
                                return reply
            except Exception:
                continue

    return "تعذر الحصول على رد من النموذج حالياً، تحقق من مفتاح OPENROUTER_API_KEY أو جرّب لاحقاً."


async def text_to_voice_bytes(text: str) -> bytes:
    out_path = "/tmp/bot_reply.mp3"
    communicate = edge_tts.Communicate(text=text, voice=VOICE_NAME)
    await communicate.save(out_path)
    with open(out_path, "rb") as f:
        return f.read()


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return

    user_id = update.effective_user.id
    if not is_authorized(user_id):
        return

    if update.message.voice:
        voice_file = await update.message.voice.get_file()
        ogg_bytes = bytes(await voice_file.download_as_bytearray())
        prompt_text = await transcribe_voice(ogg_bytes)
        if not prompt_text:
            await update.message.reply_text(
                "وصل الفويس، لكن لتفريغ الصوت مجاناً أضف مفتاح GROQ_API_KEY في متغيرات البيئة، أو أرسل رسالتك كتابة."
            )
            return
    elif update.message.text:
        prompt_text = update.message.text.strip()
    else:
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="record_voice")
    reply_text = await ask_llm(user_id, prompt_text)

    try:
        audio_bytes = await text_to_voice_bytes(reply_text)
        await update.message.reply_voice(
            voice=BytesIO(audio_bytes),
            caption=reply_text[:1024],
        )
    except Exception:
        await update.message.reply_text(reply_text)


def main():
    if not BOT_TOKEN or not OPENROUTER_API_KEY:
        raise RuntimeError("يرجى ضبط BOT_TOKEN و OPENROUTER_API_KEY في متغيرات البيئة.")

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(MessageHandler((filters.TEXT | filters.VOICE) & ~filters.COMMAND, handle_message))
    app.run_polling()


if __name__ == "__main__":
    main()
  
