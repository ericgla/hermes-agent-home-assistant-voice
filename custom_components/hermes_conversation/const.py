"""Constants for the Hermes Agent Conversation integration."""

from datetime import timedelta

DOMAIN = "hermes_conversation"

CONF_URL = "url"
CONF_API_KEY = "api_key"
CONF_MODEL = "model"
CONF_PROMPT = "prompt"
CONF_TIMEOUT = "timeout"
CONF_SESSION_KEY = "session_key"
CONF_HANDOFF = "handoff_after"
CONF_STREAM = "stream"
CONF_RESET_PHRASES = "reset_phrases"
CONF_IDLE_RESET = "idle_reset_minutes"

DEFAULT_TIMEOUT = 600
DEFAULT_HANDOFF = 15
DEFAULT_STREAM = True
MAX_HANDOFF = 29
DEFAULT_IDLE_RESET = 20
DEFAULT_SESSION_KEY = "homeassistant:assist"
DEFAULT_RESET_PHRASES = "start over, new conversation, reset conversation"
DEFAULT_PROMPT = (
    "You are answering through a smart speaker via Home Assistant Assist. "
    "Your reply will be read aloud by text-to-speech, so answer in one to "
    "three short, natural spoken sentences. Do not use markdown, lists, "
    "code blocks, URLs, emoji, or tables. Ending with a question keeps the "
    "microphone open for the user's answer, so when you need something from "
    "the user, ask for it as a question in your last sentence. Otherwise end "
    "with a statement: don't close by offering to do more or asking if there "
    "is anything else."
)
# The 1.2 default, replaced on migration when the user hasn't edited it.
DEFAULT_PROMPT_1_2 = (
    "You are answering through a smart speaker via Home Assistant Assist. "
    "Your reply will be read aloud by text-to-speech, so answer in one to "
    "three short, natural spoken sentences. Do not use markdown, lists, "
    "code blocks, URLs, emoji, or tables. Only ask a follow-up question when "
    "you genuinely need an answer, because ending with a question keeps the "
    "microphone open."
)

HEALTH_INTERVAL = timedelta(seconds=60)

SERVICE_ASK = "ask"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_MESSAGE = "message"
ATTR_CONVERSATION = "conversation"
ATTR_INSTRUCTIONS = "instructions"

HANDOFF_MESSAGE = "I'm working on that. I'll let you know when it's done."
RESET_MESSAGE = "Okay, starting a new conversation."
UNSPEAKABLE_MESSAGE = "I have an answer, but it isn't something I can read aloud."
