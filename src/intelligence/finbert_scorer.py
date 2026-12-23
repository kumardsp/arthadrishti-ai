from typing import ClassVar

import torch
import torch.nn.functional as F
from sentence_transformers import SentenceTransformer
from transformers import AutoModelForSequenceClassification, AutoTokenizer


class LocalFinBERTScorer:
    """
    Runs ProsusAI/finbert (FP16) + BAAI/bge-small-en-v1.5 on NVIDIA RTX 3060 (~600 MB VRAM total)
    to score Indian financial news sentiment, classify event impact tiers, and generate 384d embeddings.
    """

    GOVERNANCE_KEYWORDS: ClassVar[list[str]] = [
        "auditor resign", "sebi probe", "sebi order", "sebi ban", "pledge invoked",
        "pledge created", "tax raid", "ed raid", "sfio", "cbi", "fraud", "default",
        "insolvency", "nclt", "cirp", "qualified opinion", "forensic audit",
        "corporate governance", "whistleblower", "insider trading", "front running",
        "show cause notice", "show-cause notice", "accounting irregularit",
        "rating downgrade", "usfda warning", "import alert", "form 483"
    ]
    STRUCTURAL_KEYWORDS: ClassVar[list[str]] = [
        "order win", "bagged order", "wins order", "bags contract", "secures order",
        "letter of award", "loa", "work order", "order book", "mega order",
        "pli scheme", "capex", "capacity expansion", "new plant", "greenfield",
        "brownfield", "commissioned", "commercial production", "credit rating upgrade",
        "debt free", "acquisition", "demerger", "buyback", "joint venture",
        "usfda approval", "anda approval", "dcgi approval"
    ]
    MACRO_KEYWORDS: ClassVar[list[str]] = [
        "rbi", "repo rate", "mpc", "monetary policy", "crr", "slr", "inflation",
        "cpi", "gdp", "union budget", "fiscal deficit", "import duty", "export duty",
        "customs duty", "anti-dumping", "gst collection", "ministry", "cabinet approves",
        "trai", "cerc", "irdai", "dgca"
    ]

    def __init__(
        self,
        sentiment_model: str = "ProsusAI/finbert",
        embedding_model: str = "BAAI/bge-small-en-v1.5"
    ):
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.tokenizer = AutoTokenizer.from_pretrained(sentiment_model)
        self.model = AutoModelForSequenceClassification.from_pretrained(sentiment_model)
        if self.device.type == "cuda":
            self.model = self.model.half()  # FP16 Tensor Core acceleration on RTX 3060
        self.model.to(self.device)
        self.model.eval()

        # 384-dim dense embedding model matching db/schema.sql vector(384)
        self.embedder = SentenceTransformer(embedding_model, device=str(self.device))
        self.tier_anchors = {
            "GOVERNANCE_ALERT": self.embedder.encode(
                "Corporate fraud, SEBI probe, tax or ED raid, auditor resignation, default, insolvency, insider trading",
                normalize_embeddings=True,
            ),
            "STRUCTURAL_CATALYST": self.embedder.encode(
                "Company wins major order or contract, expands plant capacity, receives PLI or regulatory approval, becomes debt free",
                normalize_embeddings=True,
            ),
            "MACRO_POLICY": self.embedder.encode(
                "RBI monetary policy, repo rate decision, inflation, GDP growth, Union Budget, GST collection, import export duty",
                normalize_embeddings=True,
            ),
        }

    def classify_event_tier(self, text: str, source: str, emb=None) -> str:
        t_lower = text.lower()
        if any(k in t_lower for k in self.GOVERNANCE_KEYWORDS):
            return "GOVERNANCE_ALERT"
        if source in ("PIB", "RBI") or any(k in t_lower for k in self.MACRO_KEYWORDS):
            return "MACRO_POLICY"
        if any(k in t_lower for k in self.STRUCTURAL_KEYWORDS):
            return "STRUCTURAL_CATALYST"
        if emb is not None:
            scores = {tier: float(sum(a * b for a, b in zip(emb, vec))) for tier, vec in self.tier_anchors.items()}
            best_tier, best_score = max(scores.items(), key=lambda x: x[1])
            if best_score >= 0.62:
                return best_tier
        return "ROUTINE_NOISE"

    @torch.inference_mode()
    def score_and_embed(self, items: list[dict]) -> list[dict]:
        if not items:
            return []

        texts = [
            f"{item['headline']}. {item.get('summary', '')[:300]}".strip()
            for item in items
        ]

        # 1. Batch FinBERT sentiment inference on RTX 3060
        inputs = self.tokenizer(
            texts, padding=True, truncation=True, max_length=256, return_tensors="pt"
        ).to(self.device)
        outputs = self.model(**inputs)
        probs = F.softmax(outputs.logits, dim=-1).cpu().tolist()

        # 2. Batch 384-dim embeddings for pgvector semantic search
        embeddings = self.embedder.encode(texts, normalize_embeddings=True).tolist()

        # ProsusAI/finbert labels: [0: positive, 1: negative, 2: neutral]
        enriched = []
        for item, p, emb in zip(items, probs, embeddings):
            net_sentiment = round(p[0] - p[1], 3)  # Range: -1.000 to +1.000
            tier = self.classify_event_tier(
                f"{item['headline']} {item.get('summary', '')}",
                item.get("source", ""),
                emb=emb,
            )
            enriched.append({
                **item,
                "sentiment_score": net_sentiment,
                "event_tier": tier,
                "embedding": emb,
            })
        return enriched
