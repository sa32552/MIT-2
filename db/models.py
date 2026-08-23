"""
AVERTISSEMENT : Ne jamais stocker dans cette table :
  - noms, emails, documents d'identité ou toute PII client
  - clés privées ou seeds
  - soldes détaillés liés à une identité
Seules les adresses blockchain (pseudonymes) et les décisions de conformité sont loggées.
"""
import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Enum, DateTime, Numeric, Text
from sqlalchemy.orm import Mapped, mapped_column
from db.session import Base
import enum


class ComplianceStatus(str, enum.Enum):
    APPROVED = "APPROVED"
    AML_BLOCKED = "AML_BLOCKED"
    SANCTIONED_ADDRESS = "SANCTIONED_ADDRESS"
    PROVIDER_ERROR = "PROVIDER_ERROR"


class ComplianceLog(Base):
    __tablename__ = "compliance_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # Adresse blockchain — pseudonyme, pas une PII directe
    sender_address: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    receiver_address: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    chain: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_usdc: Mapped[float] = mapped_column(Numeric(20, 6), nullable=False)
    status: Mapped[ComplianceStatus] = mapped_column(Enum(ComplianceStatus), nullable=False, index=True)
    # Source de la décision : "chainlink_ace", "trm_labs", "internal"
    decision_source: Mapped[str] = mapped_column(String(32), nullable=False)
    # Détail non-sensible (ex: "OFAC SDN match", "high_risk_jurisdiction")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
