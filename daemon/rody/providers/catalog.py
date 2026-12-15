"""Provider catalog: 64 LLM endpoints Rody can route to.

Each entry is a declarative fact: where the endpoint lives, which environment
variable carries the key, how authentication is shaped, and whether the server
runs locally. Routing decisions and the vault are separate concerns.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: str
    name: str
    base_url: str
    env: str
    auth: str = "bearer"        # bearer | x-api-key | api-key | gcp | oauth | none
    dialect: str = "openai"     # openai | anthropic
    local: bool = False
    requires_base: bool = False
    website: str = ""
    note: str = ""

    @property
    def needs_key(self) -> bool:
        return bool(self.env) and self.auth not in {"none", "oauth"}

    @property
    def usable(self) -> bool:
        """Can a user supply credentials for it today?"""
        return self.auth not in {"gcp", "oauth"}


PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(id="agnes", name="Agnes AI", base_url="https://apihub.agnes-ai.com/v1", env="AGNES_API_KEY", website="https://agnes-ai.com/"),
    ProviderSpec(id="alibaba_cloud", name="Alibaba Cloud", base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1", env="ALIBABA_CLOUD_API_KEY", website="https://www.alibabacloud.com/en/product/modelstudio"),
    ProviderSpec(id="anthropic", name="Anthropic", base_url="https://api.anthropic.com/v1", env="ANTHROPIC_API_KEY", auth="x-api-key", dialect="anthropic", website="https://www.anthropic.com/"),
    ProviderSpec(id="atlascloud", name="Atlas Cloud", base_url="https://api.atlascloud.ai/v1", env="ATLASCLOUD_API_KEY", website="https://www.atlascloud.ai/"),
    ProviderSpec(id="azure_openai", name="Azure OpenAI", base_url="", env="AZURE_OPENAI_API_KEY", auth="api-key", requires_base=True, website="https://azure.microsoft.com/en-us/products/ai-services/openai-service/", note="Set the base URL to your resource endpoint."),
    ProviderSpec(id="bedrock", name="Amazon Bedrock", base_url="https://bedrock-mantle.us-east-1.api.aws/v1", env="AWS_BEARER_TOKEN_BEDROCK", website="https://aws.amazon.com/bedrock/", note="Bearer token from Amazon Bedrock Mantle; region-scoped."),
    ProviderSpec(id="cerebras", name="Cerebras", base_url="https://api.cerebras.ai/v1", env="CEREBRAS_API_KEY", website="https://www.cerebras.ai/"),
    ProviderSpec(id="cheaperinference", name="Cheaper Inference", base_url="https://api.cheaperinference.com/v1", env="CHEAPER_INFERENCE_API_KEY", website="https://cheaperinference.com/"),
    ProviderSpec(id="chutes", name="Chutes", base_url="https://llm.chutes.ai/v1", env="CHUTES_API_KEY", website="https://chutes.ai/"),
    ProviderSpec(id="cline_pass", name="ClinePass", base_url="https://api.cline.bot/api/v1", env="CLINE_API_KEY", website="https://cline.bot/"),
    ProviderSpec(id="cloudflare", name="Cloudflare", base_url="https://api.cloudflare.com/client/v4", env="CLOUDFLARE_API_TOKEN", website="https://www.cloudflare.com/developer-platform/products/workers-ai/", note="Set the base URL to your account-scoped AI endpoint."),
    ProviderSpec(id="cohere", name="Cohere", base_url="https://api.cohere.ai/compatibility/v1", env="COHERE_API_KEY", website="https://cohere.com/"),
    ProviderSpec(id="custom", name="Custom OpenAI-compatible endpoint", base_url="", env="RODY_CUSTOM_API_KEY", requires_base=True, note="Any OpenAI-compatible server: LM Studio, vLLM, a proxy..."),
    ProviderSpec(id="deepinfra", name="DeepInfra", base_url="https://api.deepinfra.com/v1/openai", env="DEEPINFRA_API_KEY", website="https://deepinfra.com/"),
    ProviderSpec(id="deepseek", name="DeepSeek", base_url="https://api.deepseek.com", env="DEEPSEEK_API_KEY", website="https://www.deepseek.com/"),
    ProviderSpec(id="experiential", name="Experiential Labs", base_url="https://api.experientiallabs.ai/v1", env="EXPLABS_API_KEY", website="https://www.experientiallabs.ai/"),
    ProviderSpec(id="featherless", name="Featherless AI", base_url="https://api.featherless.ai/v1", env="FEATHERLESS_API_KEY", website="https://featherless.ai/"),
    ProviderSpec(id="fireworks", name="Fireworks", base_url="https://api.fireworks.ai/inference/v1", env="FIREWORKS_API_KEY", website="https://fireworks.ai/"),
    ProviderSpec(id="gemini", name="Gemini", base_url="https://generativelanguage.googleapis.com/v1beta/", env="GEMINI_API_KEY", website="https://ai.google.dev/"),
    ProviderSpec(id="github_copilot", name="GitHub Copilot", base_url="https://api.githubcopilot.com", env="", auth="oauth", website="https://github.com/features/copilot", note="Sign in with the Copilot extension; token comes from the editor."),
    ProviderSpec(id="github_models", name="GitHub Models", base_url="https://models.github.ai/inference", env="GITHUB_TOKEN", website="https://github.com/marketplace/models", note="Uses a GitHub token with models:read."),
    ProviderSpec(id="groq", name="Groq", base_url="https://api.groq.com/openai/v1", env="GROQ_API_KEY", website="https://groq.com/"),
    ProviderSpec(id="huggingface", name="Hugging Face", base_url="https://router.huggingface.co/v1", env="HUGGINGFACE_API_KEY", website="https://huggingface.co/"),
    ProviderSpec(id="kilo", name="Kilo.ai", base_url="https://api.kilo.ai/api/gateway", env="KILO_API_KEY", website="https://kilo.ai/"),
    ProviderSpec(id="kimi", name="Kimi", base_url="https://api.moonshot.ai/v1", env="KIMI_API_KEY", website="https://www.kimi.com/"),
    ProviderSpec(id="kimi_code", name="Kimi Code", base_url="https://api.kimi.com/coding/v1", env="KIMI_CODE_API_KEY", website="https://www.kimi.com/code"),
    ProviderSpec(id="lightning", name="Lightning AI", base_url="https://lightning.ai/api/v1", env="LIGHTNING_API_KEY", website="https://lightning.ai/"),
    ProviderSpec(id="llamacpp", name="LLaMA.cpp", base_url="http://localhost:8080/v1", env="", auth="none", local=True, website="https://github.com/ggml-org/llama.cpp"),
    ProviderSpec(id="llm7", name="LLM7.io", base_url="https://api.llm7.io/v1", env="LLM7_API_KEY", website="https://llm7.io/"),
    ProviderSpec(id="lmstudio", name="LM Studio", base_url="http://localhost:1234/v1", env="", auth="none", local=True, website="https://lmstudio.ai/"),
    ProviderSpec(id="minimax", name="MiniMax", base_url="https://api.minimax.io/v1", env="MINIMAX_API_KEY", website="https://www.minimax.io/"),
    ProviderSpec(id="mistral", name="Mistral", base_url="https://api.mistral.ai/v1", env="MISTRAL_API_KEY", website="https://mistral.ai/"),
    ProviderSpec(id="mistral_codestral", name="Mistral Codestral", base_url="https://codestral.mistral.ai/v1", env="CODESTRAL_API_KEY", website="https://mistral.ai/"),
    ProviderSpec(id="nararoute", name="NaraRoute", base_url="https://router.bynara.id/v1", env="NARAROUTE_API_KEY", website="https://router.bynara.id/"),
    ProviderSpec(id="nebius", name="Nebius Token Factory", base_url="https://api.tokenfactory.nebius.com/v1", env="NEBIUS_API_KEY", website="https://tokenfactory.nebius.com/"),
    ProviderSpec(id="novita", name="Novita AI", base_url="https://api.novita.ai/openai/v1", env="NOVITA_API_KEY", website="https://novita.ai/"),
    ProviderSpec(id="nvidia_nim", name="NVIDIA NIM", base_url="https://integrate.api.nvidia.com/v1", env="NVIDIA_NIM_API_KEY", website="https://build.nvidia.com/"),
    ProviderSpec(id="ollama", name="Ollama", base_url="http://localhost:11434", env="", auth="none", local=True, website="https://ollama.com/"),
    ProviderSpec(id="ollama_cloud", name="Ollama Cloud", base_url="https://ollama.com/v1", env="OLLAMA_API_KEY", website="https://ollama.com/"),
    ProviderSpec(id="open_router", name="OpenRouter", base_url="https://openrouter.ai/api/v1", env="OPENROUTER_API_KEY", website="https://openrouter.ai/"),
    ProviderSpec(id="openai", name="OpenAI / ChatGPT", base_url="https://chatgpt.com/backend-api/codex", env="", auth="oauth", website="https://openai.com/", note="ChatGPT subscription endpoint, not an API key."),
    ProviderSpec(id="openai_api", name="OpenAI API", base_url="https://api.openai.com/v1", env="OPENAI_API_KEY", website="https://platform.openai.com/"),
    ProviderSpec(id="opencode_go", name="OpenCode Go", base_url="https://opencode.ai/zen/go/v1", env="OPENCODE_API_KEY", website="https://opencode.ai/go"),
    ProviderSpec(id="opencode_zen", name="OpenCode Zen", base_url="https://opencode.ai/zen/v1", env="OPENCODE_API_KEY", website="https://opencode.ai/zen"),
    ProviderSpec(id="opper", name="Opper", base_url="https://api.opper.ai/v3/compat", env="OPPER_API_KEY", website="https://opper.ai/"),
    ProviderSpec(id="orcarouter", name="OrcaRouter", base_url="https://api.orcarouter.ai/v1", env="ORCAROUTER_API_KEY", website="https://www.orcarouter.ai/"),
    ProviderSpec(id="pollinations", name="Pollinations (free)", base_url="https://text.pollinations.ai/openai", env="", auth="none", website="https://pollinations.ai/", note="Free tier; works with no key."),
    ProviderSpec(id="poolside", name="Poolside AI", base_url="https://inference.poolside.ai/v1", env="POOLSIDE_API_KEY", website="https://poolside.ai/"),
    ProviderSpec(id="qwencloud", name="QwenCloud Token Plan", base_url="", env="QWENCLOUD_API_KEY", requires_base=True, website="https://qwencloud.com/", note="Token plan base URL is account-scoped; set it explicitly."),
    ProviderSpec(id="qwencloud_coding", name="QwenCloud Coding Plan", base_url="https://coding-intl.dashscope.aliyuncs.com/v1", env="QWENCLOUD_CODING_API_KEY", website="https://qwencloud.com/"),
    ProviderSpec(id="sambanova", name="SambaNova", base_url="https://api.sambanova.ai/v1", env="SAMBANOVA_API_KEY", website="https://sambanova.ai/"),
    ProviderSpec(id="scaleway", name="Scaleway", base_url="https://api.scaleway.ai/v1", env="SCW_SECRET_KEY", website="https://www.scaleway.com/"),
    ProviderSpec(id="siliconflow", name="SiliconFlow", base_url="https://api.siliconflow.com/v1", env="SILICONFLOW_API_KEY", website="https://siliconflow.com/"),
    ProviderSpec(id="together", name="Together AI", base_url="https://api.together.ai/v1", env="TOGETHER_API_KEY", website="https://www.together.ai/"),
    ProviderSpec(id="tokenrouter", name="TokenRouter", base_url="https://api.tokenrouter.com/v1", env="TOKENROUTER_API_KEY", website="https://www.tokenrouter.com/"),
    ProviderSpec(id="vercel", name="Vercel AI Gateway", base_url="https://ai-gateway.vercel.sh/v1", env="AI_GATEWAY_API_KEY", website="https://vercel.com/ai-gateway"),
    ProviderSpec(id="vertex", name="Google Vertex AI", base_url="https://aiplatform.googleapis.com", env="", auth="gcp", website="https://cloud.google.com/vertex-ai", note="Needs a Google Cloud project, location and an access token."),
    ProviderSpec(id="wafer", name="Wafer", base_url="https://pass.wafer.ai/v1", env="WAFER_API_KEY", website="https://www.wafer.ai/"),
    ProviderSpec(id="wandb", name="W&B Inference", base_url="https://api.inference.wandb.ai/v1", env="WANDB_API_KEY", website="https://wandb.ai/site/inference/"),
    ProviderSpec(id="xai", name="xAI (Grok)", base_url="https://api.x.ai/v1", env="XAI_API_KEY", website="https://x.ai/"),
    ProviderSpec(id="xkiro", name="xKiro", base_url="https://api.xkiro.com/v1", env="XKIRO_API_KEY", website="https://xkiro.com/"),
    ProviderSpec(id="zai", name="Z.ai Coding Plan", base_url="https://api.z.ai/api/coding/paas/v4", env="ZAI_API_KEY", website="https://z.ai/"),
    ProviderSpec(id="zai_api", name="Z.ai API", base_url="https://api.z.ai/api/paas/v4", env="ZAI_API_KEY", website="https://z.ai/"),
    ProviderSpec(id="zenmux", name="ZenMux", base_url="https://zenmux.ai/api/v1", env="ZENMUX_API_KEY", website="https://zenmux.ai/"),
)

BY_ID: dict[str, ProviderSpec] = {p.id: p for p in PROVIDERS}


def get(provider_id: str) -> ProviderSpec:
    try:
        return BY_ID[provider_id]
    except KeyError:
        raise KeyError(f"unknown provider {provider_id!r}") from None


def by_env(env_name: str) -> list[ProviderSpec]:
    return [p for p in PROVIDERS if p.env == env_name]

