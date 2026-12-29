import os

OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY', '')
# Overridable via Vercel env vars without a code change.
OPENAI_MODEL = os.environ.get('OPENAI_MODEL', 'gpt-6.1-terra')
# Reasoning models only; set to an empty string for models that reject the parameter.
OPENAI_REASONING_EFFORT = os.environ.get('OPENAI_REASONING_EFFORT', 'low')
# Per attempt; the engine shortens a corrective attempt to fit OPENAI_TOTAL_BUDGET_SECONDS.
OPENAI_TIMEOUT_SECONDS = float(os.environ.get('OPENAI_TIMEOUT_SECONDS', '35'))
# All attempts together; must stay below vercel.json maxDuration (60s) so clients get a JSON error.
OPENAI_TOTAL_BUDGET_SECONDS = float(os.environ.get('OPENAI_TOTAL_BUDGET_SECONDS', '52'))
# Upper bound on billed output (including reasoning) per attempt; a full 45-minute flow needs far less.
OPENAI_MAX_OUTPUT_TOKENS = int(os.environ.get('OPENAI_MAX_OUTPUT_TOKENS', '8000'))
