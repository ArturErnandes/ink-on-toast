"""One-time suggestions. Only PostgreSQL is consulted during collection."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceSpec:
    key: str
    name: str
    url: str
    topics: tuple[str, ...]
    kind: str = "feed"
    priority: int = 0


TOPICS = {
    "ai": "Искусственный интеллект",
    "tech": "Техника и робототехника",
    "it": "IT и разработка",
    "security": "Информационная безопасность",
    "finance": "Финансы",
    "science": "Наука",
    "biology": "Биология",
}

# Personal Telegram subscriptions are supplied at initialization, never in the image.
SOURCES = (
    SourceSpec("hugging-face", "Hugging Face", "https://huggingface.co/blog/feed.xml", ("ai",)),
    SourceSpec(
        "simon-willison",
        "Simon Willison",
        "https://simonwillison.net/atom/everything/",
        (
            "ai",
            "it",
        ),
    ),
    SourceSpec(
        "mit-tech-review",
        "MIT Technology Review",
        "https://www.technologyreview.com/feed/",
        (
            "ai",
            "tech",
            "science",
        ),
    ),
    SourceSpec("opennet", "OpenNET", "https://www.opennet.ru/opennews/opennews_all.rss", ("it",)),
    SourceSpec(
        "kod",
        "Код.ру",
        "https://kod.ru/rss",
        (
            "tech",
            "it",
        ),
    ),
    SourceSpec(
        "bleeping-computer",
        "BleepingComputer",
        "https://www.bleepingcomputer.com/feed/",
        ("security",),
    ),
    SourceSpec("securelist", "Securelist", "https://securelist.ru/feed/", ("security",)),
    SourceSpec(
        "toms-hardware", "Tom’s Hardware", "https://www.tomshardware.com/feeds.xml", ("tech",)
    ),
    SourceSpec("wylsacom", "Wylsacom", "https://wylsa.com/feed/", ("tech",)),
    SourceSpec(
        "robot-report",
        "The Robot Report",
        "https://www.therobotreport.com/feed/",
        (
            "tech",
            "ai",
        ),
    ),
    SourceSpec("hackaday", "Hackaday", "https://hackaday.com/feed/", ("tech",)),
    SourceSpec(
        "raspberry-pi",
        "Raspberry Pi",
        "https://www.raspberrypi.com/news/feed/",
        (
            "tech",
            "it",
        ),
    ),
    SourceSpec("finextra", "Finextra", "https://www.finextra.com/rss/headlines.aspx", ("finance",)),
    SourceSpec("bank-of-russia", "Банк России", "https://www.cbr.ru/rss/RssPress", ("finance",)),
    SourceSpec(
        "quanta",
        "Quanta Magazine",
        "https://www.quantamagazine.org/feed/",
        (
            "science",
            "biology",
        ),
    ),
    SourceSpec(
        "hf-papers",
        "Hugging Face Daily Papers",
        "https://huggingface.co/api/daily_papers",
        ("ai",),
        kind="hf-daily",
    ),
    SourceSpec(
        "hf-trending",
        "Hugging Face Trending Papers",
        "https://huggingface.co/papers/trending",
        ("ai",),
        kind="hf-trending",
    ),
    SourceSpec(
        "hf-models",
        "Hugging Face Trending Models",
        "https://huggingface.co/api/models?sort=trendingScore&limit=40",
        ("ai",),
        kind="hf-models",
    ),
    SourceSpec("arxiv-cl", "arXiv cs.CL", "https://rss.arxiv.org/rss/cs.CL", ("ai",)),
    SourceSpec("arxiv-lg", "arXiv cs.LG", "https://rss.arxiv.org/rss/cs.LG", ("ai",)),
    SourceSpec("arxiv-ai", "arXiv cs.AI", "https://rss.arxiv.org/rss/cs.AI", ("ai",)),
    SourceSpec(
        "github",
        "GitHub Trending",
        "https://github.com/trending?since=daily",
        (
            "ai",
            "it",
        ),
        kind="github",
    ),
    SourceSpec(
        "hacker-news",
        "Hacker News",
        "https://hn.algolia.com/api/v1/search_by_date?tags=story",
        (
            "ai",
            "it",
        ),
        kind="hn",
    ),
    SourceSpec("openai", "OpenAI", "https://openai.com/news/rss.xml", ("ai",)),
    SourceSpec("deepmind", "Google DeepMind", "https://deepmind.google/blog/rss.xml", ("ai",)),
    SourceSpec("google-research", "Google Research", "https://research.google/blog/rss/", ("ai",)),
    SourceSpec(
        "anthropic", "Anthropic", "https://www.anthropic.com/news", ("ai",), kind="anthropic"
    ),
    SourceSpec("meta", "Meta AI", "https://ai.meta.com/blog/", ("ai",), kind="meta"),
    SourceSpec(
        "microsoft", "Microsoft Research", "https://www.microsoft.com/en-us/research/feed/", ("ai",)
    ),
    SourceSpec(
        "apple",
        "Apple Machine Learning Research",
        "https://machinelearning.apple.com/rss.xml",
        (
            "ai",
            "tech",
        ),
    ),
    SourceSpec(
        "nvidia",
        "NVIDIA",
        "https://developer.nvidia.com/blog/feed",
        (
            "ai",
            "tech",
        ),
    ),
    SourceSpec("ai2", "Ai2", "https://allenai.org/rss.xml", ("ai",)),
    SourceSpec("mistral", "Mistral AI", "https://mistral.ai/rss.xml", ("ai",)),
    SourceSpec("interconnects", "Interconnects", "https://www.interconnects.ai/feed", ("ai",)),
    SourceSpec("importai", "Import AI", "https://jack-clark.net/feed/", ("ai",)),
    SourceSpec(
        "latentspace",
        "Latent Space",
        "https://www.latent.space/feed",
        (
            "ai",
            "it",
        ),
    ),
)
