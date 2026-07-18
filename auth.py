"""
Azure AD / Entra ID auth via your existing `az login` session — used as the
fallback when no AZURE_OPENAI_API_KEY is configured, so no API keys are
stored anywhere. DefaultAzureCredential will pick up:

  1. Environment variables (if set)
  2. Managed Identity (if running in Azure)
  3. Azure CLI login (`az login`)  <-- this is the one you want
  4. VS Code / other IDE logins

When AZURE_OPENAI_API_KEY is set, the agent uses that key instead and this
module is not invoked (see agent.py / config.auth_method).

The token scope for Azure OpenAI / Cognitive Services is fixed:
"https://cognitiveservices.azure.com/.default"
"""

from azure.identity import DefaultAzureCredential, get_bearer_token_provider

_TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"


def get_token_provider():
    """
    Returns a callable that yields a fresh bearer token on each call.
    The openai SDK's azure_ad_token_provider expects exactly this shape,
    and it handles caching/refresh internally.
    """
    credential = DefaultAzureCredential(
        exclude_environment_credential=False,
      exclude_managed_identity_credential=True,
        exclude_shared_token_cache_credential=False,
        exclude_visual_studio_code_credential=True,  # avoid noisy failures if unused
        exclude_cli_credential=False,
    )
    return get_bearer_token_provider(credential, _TOKEN_SCOPE)
