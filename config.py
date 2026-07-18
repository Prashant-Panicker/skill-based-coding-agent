"""
Configuration for the Azure OpenAI coding agent.

All values are read from environment variables so you never hardcode
secrets, endpoints, deployment/model names, or environment-specific
settings into the code. Put these in a .env file (see .env.example) or
export them in your shell before running main.py.

Required (no defaults — must be provided):
    AZURE_OPENAI_ENDPOINT or ENDPOINT_URL       e.g. https://my-resource.openai.azure.com
    AZURE_OPENAI_DEPLOYMENT or DEPLOYMENT_NAME  the deployment name (not the base model name)

Authentication (optional — pick one):
    AZURE_OPENAI_API_KEY       if set, the agent authenticates with this API key.
                               If unset, it falls back to Azure AD / `az login`
                               (DefaultAzureCredential). Never commit this value.

Optional:
    AZURE_OPENAI_API_VERSION   default "2024-10-21"
    AGENT_AUTO_APPROVE         "1" to skip confirmation prompts on writes/shell
    AGENT_MAX_TURNS            max tool-call loop iterations (default 25)
    AGENT_MAX_OUTPUT_TOKENS     max model output tokens per turn (default 30000)
    AGENT_SHELL_TIMEOUT        seconds before a shell command is killed (default 60)
    AGENT_FETCH_TIMEOUT        seconds before fetch_url's curl call is killed (default 20)
    AGENT_FETCH_MAX_CHARS      max chars of a fetched page kept before truncation (default 15000)
    AGENT_FETCH_ALLOWED_DOMAINS  comma-separated domains that REPLACE the default fetch_url allowlist
    AGENT_FETCH_EXTRA_DOMAINS    comma-separated domains ADDED to the default fetch_url allowlist
    AGENT_INPUT_COST_PER_1M      deployment input-token price per million (default 0/unavailable)
    AGENT_OUTPUT_COST_PER_1M     deployment output-token price per million (default 0/unavailable)
"""

import os
import sys


class Config:
    def __init__(self):
        self.endpoint = os.environ.get(
            "AZURE_OPENAI_ENDPOINT",
            os.environ.get("ENDPOINT_URL", ""),
        ).rstrip("/")
        self.deployment = os.environ.get(
            "AZURE_OPENAI_DEPLOYMENT",
            os.environ.get("DEPLOYMENT_NAME", ""),
        )
        self.api_version = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-10-21")
        # Optional API-key auth. If set, it takes precedence over Azure AD /
        # `az login`. Kept out of any log/print output — see auth_method.
        self.api_key = os.environ.get("AZURE_OPENAI_API_KEY", "").strip()
        self.api_mode = os.environ.get("AZURE_OPENAI_API_MODE", "responses")
        self.auto_approve = os.environ.get("AGENT_AUTO_APPROVE", "0") == "1"
        self.max_turns = int(os.environ.get("AGENT_MAX_TURNS", "25"))
        try:
            self.max_output_tokens = int(os.environ.get("AGENT_MAX_OUTPUT_TOKENS", "30000"))
        except ValueError as error:
            raise ValueError("AGENT_MAX_OUTPUT_TOKENS must be a positive integer.") from error
        if self.max_output_tokens <= 0:
            raise ValueError("AGENT_MAX_OUTPUT_TOKENS must be a positive integer.")
        self.shell_timeout = int(os.environ.get("AGENT_SHELL_TIMEOUT", "60"))
        # Long-reasoning models (e.g. gpt-5.4 pro style) can take several
        # minutes per turn. This is the max time we'll wait for a single
        # chat.completions call before the SDK gives up client-side.
        self.request_timeout = int(os.environ.get("AGENT_REQUEST_TIMEOUT", "1800"))

        # Optional: semantic_search tool is only registered if this is set.
        self.embedding_deployment = os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "")

        # Repo map: symbol index injected into the system prompt.
        self.repo_map_max_files = int(os.environ.get("AGENT_REPO_MAP_MAX_FILES", "2000"))
        self.repo_map_max_chars = int(os.environ.get("AGENT_REPO_MAP_MAX_CHARS", "8000"))

        # Context trimming: keep only the last N tool results in full; older
        # ones get collapsed to a short placeholder to save context on long
        # sessions in large repos.
        self.context_keep_full = int(os.environ.get("AGENT_CONTEXT_KEEP_FULL", "8"))
        self.input_cost_per_million = float(os.environ.get("AGENT_INPUT_COST_PER_1M", "0"))
        self.output_cost_per_million = float(os.environ.get("AGENT_OUTPUT_COST_PER_1M", "0"))

        # fetch_url tool (skills.py): how long curl is allowed to take, and
        # how many chars of a fetched page get kept before being truncated,
        # so a large docs page can't blow up the model's context window.
        self.fetch_timeout = int(os.environ.get("AGENT_FETCH_TIMEOUT", "20"))
        self.fetch_max_bytes = int(os.environ.get("AGENT_FETCH_MAX_CHARS", "15000"))

        # fetch_url is restricted to a fixed allowlist of software-development
        # knowledge-base domains (see skills.DEFAULT_FETCH_ALLOWED_DOMAINS) so
        # it can't be used as a general-purpose browser. Set
        # AGENT_FETCH_ALLOWED_DOMAINS (comma-separated) to replace that list
        # entirely, or AGENT_FETCH_EXTRA_DOMAINS (comma-separated) to add a
        # few project-specific domains on top of the default list.
        raw_allowed = os.environ.get("AGENT_FETCH_ALLOWED_DOMAINS", "")
        self.fetch_allowed_domains_override = (
            [d.strip().lower() for d in raw_allowed.split(",") if d.strip()] if raw_allowed else None
        )
        raw_extra = os.environ.get("AGENT_FETCH_EXTRA_DOMAINS", "")
        self.fetch_extra_domains = [d.strip().lower() for d in raw_extra.split(",") if d.strip()]

    @property
    def auth_method(self):
        """Which credential the client will use, safe to display/log.

        Returns "api-key" when AZURE_OPENAI_API_KEY is set (it takes
        precedence), otherwise "azure-ad" for the `az login` /
        DefaultAzureCredential fallback. Never returns the key itself.
        """
        return "api-key" if self.api_key else "azure-ad"

    def validate(self):
        missing = []
        if not self.endpoint:
            missing.append("AZURE_OPENAI_ENDPOINT or ENDPOINT_URL")
        if not self.deployment:
            missing.append("AZURE_OPENAI_DEPLOYMENT or DEPLOYMENT_NAME")
        if missing:
            print(f"Missing required environment variables: {', '.join(missing)}", file=sys.stderr)
            print("Set them and try again, e.g.:", file=sys.stderr)
            print('  export ENDPOINT_URL="https://<your-resource>.openai.azure.com"', file=sys.stderr)
            print('  export DEPLOYMENT_NAME="<your-deployment-name>"', file=sys.stderr)
            sys.exit(1)


config = Config()
