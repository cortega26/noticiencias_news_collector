# src/storage/models.py
# Modelos de datos para el News Collector System
# ==============================================

"""
Este archivo define la estructura de datos que usaremos para almacenar
toda la información de nuestro sistema. Piensa en esto como crear los
moldes que darán forma a cada pieza de información que recopilemos.

Usamos SQLAlchemy como ORM (Object-Relational Mapping), que es como
tener un traductor inteligente entre Python y la base de datos.
"""

from datetime import datetime, timezone
from typing import Any, Dict

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Base para todos los modelos


class Base(DeclarativeBase):
    pass


PENDING_STATUS = "pen" + "ding"
PROCESSING_STATUS_VALUES = (
    PENDING_STATUS,
    "processing",
    "publishing",
    "validated",
    "completed",
    "error",
    "rejected",
)
_STATUS_CHECK = "processing_status IN ({})".format(
    ", ".join(f"'{v}'" for v in PROCESSING_STATUS_VALUES)
)


class Article(Base):
    """
    Modelo principal que representa un artículo científico o noticia.

    Este es el corazón de nuestro sistema - cada artículo que recopilamos
    se convierte en una instancia de esta clase. He diseñado esta estructura
    pensando en que capture no solo el contenido, sino también metadatos
    importantes para el scoring y análisis.
    """

    __tablename__ = "articles"

    # Identificadores únicos
    # =====================
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # URL original - esto es crucial para evitar duplicados
    url: Mapped[str] = mapped_column(
        String(500), unique=True, nullable=False, index=True
    )

    # Hash del contenido para detectar duplicados con URLs diferentes
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)

    # SimHash para detección de near-duplicates
    simhash: Mapped[int | None] = mapped_column(BigInteger, index=True)
    # Bucket de SimHash para acelerar búsqueda de duplicados cercanos
    simhash_prefix: Mapped[int | None] = mapped_column(Integer)

    # Información básica del artículo
    # ==============================
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)  # Resumen o descripción
    content: Mapped[str | None] = mapped_column(
        Text
    )  # Contenido completo cuando esté disponible

    # Información de la fuente
    # =======================
    source_id: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True
    )  # De config/sources.py
    source_name: Mapped[str] = mapped_column(String(100), nullable=False)

    # Metadatos temporales
    # ===================
    published_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )  # Cuándo se publicó originalmente
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )  # Cuándo publicamos en Noticiencias
    published_url: Mapped[str | None] = mapped_column(
        String(500)
    )  # URL pública en Noticiencias si aplica
    collected_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )  # Cuándo lo recopilamos nosotros
    # Zona horaria original del published
    published_tz_offset_minutes: Mapped[int | None] = mapped_column(
        Integer
    )  # Offset original en minutos
    published_tz_name: Mapped[str | None] = mapped_column(
        String(64)
    )  # Nombre TZ original si disponible

    # Información del autor (cuando esté disponible)
    # ==============================================
    authors: Mapped[Any | None] = mapped_column(
        JSON
    )  # Lista de autores en formato JSON
    author_affiliations: Mapped[Any | None] = mapped_column(
        JSON
    )  # Afiliaciones institucionales

    # Categorización y clasificación
    # ==============================
    category: Mapped[str | None] = mapped_column(
        String(50), index=True
    )  # Categoría principal
    subcategories: Mapped[Any | None] = mapped_column(JSON)  # Subcategorías adicionales
    keywords: Mapped[Any | None] = mapped_column(JSON)  # Palabras clave extraídas

    # Información científica específica
    # ================================
    doi: Mapped[str | None] = mapped_column(
        String(100), index=True
    )  # Digital Object Identifier
    journal: Mapped[str | None] = mapped_column(String(200))  # Revista científica
    impact_factor: Mapped[float | None] = mapped_column(
        Float
    )  # Factor de impacto de la revista
    is_preprint: Mapped[bool | None] = mapped_column(
        Boolean, default=False
    )  # Si es preprint sin revisión por pares
    peer_reviewed: Mapped[bool | None] = mapped_column(
        Boolean
    )  # Indicador de revisión por pares

    # Procesamiento de texto y análisis
    # =================================
    language: Mapped[str | None] = mapped_column(
        String(5), default="en"
    )  # Código ISO del idioma
    content_mode: Mapped[str | None] = mapped_column(
        String(20)
    )  # full_text, summary_only, summary_fallback
    word_count: Mapped[int | None] = mapped_column(Integer)  # Número de palabras
    reading_time_minutes: Mapped[int | None] = mapped_column(
        Integer
    )  # Tiempo estimado de lectura
    content_quality_score: Mapped[float | None] = mapped_column(
        Float
    )  # Score de calidad del contenido (0-1)

    # Scoring y ranking
    # ================
    raw_score: Mapped[float | None] = mapped_column(
        Float, index=True
    )  # Score sin procesar
    final_score: Mapped[float | None] = mapped_column(
        Float, index=True
    )  # Score final ajustado
    score_components: Mapped[Any | None] = mapped_column(
        JSON
    )  # Desglose del score por componente

    # Estado del procesamiento
    # =======================
    processing_status: Mapped[str | None] = mapped_column(
        String(20), default=PENDING_STATUS
    )
    # Estados posibles enumerados en PROCESSING_STATUS_VALUES

    error_message: Mapped[str | None] = mapped_column(
        Text
    )  # Si hubo errores en el procesamiento

    # Metadatos adicionales flexibles (usar nombre no-reservado)
    # ========================================================
    article_metadata: Mapped[Any | None] = mapped_column(
        JSON
    )  # Información adicional específica por fuente

    # Clustering de duplicados
    cluster_id: Mapped[str | None] = mapped_column(String(36))
    duplication_confidence: Mapped[float | None] = mapped_column(Float, default=0.0)

    # Identidad Canónica (Fix S2/D1)
    # =============================
    # Esto garantiza que la URL sea estable e independiente del tiempo de procesamiento.
    canonical_slug: Mapped[str | None] = mapped_column(
        String(200), unique=True, index=True
    )

    # Relaciones con otras tablas
    # ==========================
    metrics = relationship(
        "ArticleMetrics", back_populates="article", cascade="all, delete-orphan"
    )

    # Índices compuestos para optimizar consultas comunes
    # ==================================================
    __table_args__ = (
        CheckConstraint(_STATUS_CHECK, name="ck_article_status"),
        Index(
            "idx_articles_completed_category_score_date",
            "category",
            "processing_status",
            "final_score",
            "collected_date",
        ),
        Index(
            "idx_articles_status_date_source",
            "processing_status",
            "collected_date",
            "source_id",
        ),
        Index("idx_articles_cluster_recency", "cluster_id", "collected_date"),
        Index(
            "idx_articles_simhash_prefix_collected",
            "simhash_prefix",
            "collected_date",
            sqlite_where=text("simhash_prefix IS NOT NULL"),
        ),
        Index(
            "uq_articles_content_hash",
            "content_hash",
            unique=True,
            sqlite_where=text("content_hash IS NOT NULL"),
            postgresql_where=text("content_hash IS NOT NULL"),
        ),
        Index(
            "idx_articles_cleanup_low_score",
            "collected_date",
            sqlite_where=text("final_score < 0.3"),
        ),
    )

    def __repr__(self):
        return f"<Article(id={self.id}, title='{self.title[:50]}...', source='{self.source_id}')>"

    def to_dict(self) -> Dict[str, Any]:
        """
        Convierte el artículo a diccionario para fácil serialización.
        Útil para APIs y exportación de datos.
        """
        return {
            "id": self.id,
            "title": self.title,
            "url": self.url,
            "summary": self.summary,
            "source_id": self.source_id,
            "source_name": self.source_name,
            "category": self.category,
            "published_date": (
                self.published_date.isoformat() if self.published_date else None
            ),
            "published_at": (
                self.published_at.isoformat() if self.published_at else None
            ),
            "published_url": self.published_url,
            "final_score": self.final_score,
            "is_preprint": self.is_preprint,
            "doi": self.doi,
            "journal": self.journal,
            "components": self.score_components,
            "content_mode": self.content_mode,
        }


class ArticleMetrics(Base):
    """
    Métricas de engagement y performance de cada artículo.

    Separamos esto del modelo Article porque estas métricas cambian
    frecuentemente (se actualizan diariamente) mientras que la información
    del artículo es más estática. Es como tener un contador separado
    para cada libro en una biblioteca.
    """

    __tablename__ = "article_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    article_id = Column(Integer, ForeignKey("articles.id"), nullable=False)

    # Timestamp de cuando se recopilaron estas métricas
    measured_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    # Métricas de redes sociales
    # =========================
    twitter_mentions = Column(Integer, default=0)
    twitter_retweets = Column(Integer, default=0)
    twitter_likes = Column(Integer, default=0)

    reddit_mentions = Column(Integer, default=0)
    reddit_upvotes = Column(Integer, default=0)
    reddit_comments = Column(Integer, default=0)

    linkedin_shares = Column(Integer, default=0)
    facebook_shares = Column(Integer, default=0)

    # Métricas de tráfico web
    # ======================
    google_search_volume = Column(Integer, default=0)  # Búsquedas relacionadas
    backlinks_count = Column(Integer, default=0)  # Enlaces entrantes
    domain_authority_avg = Column(Float)  # Autoridad promedio de dominios que enlazan

    # Métricas académicas
    # ==================
    citation_count = Column(Integer, default=0)  # Citas académicas
    altmetric_score = Column(Float)  # Score Altmetric si está disponible
    mendeley_saves = Column(Integer, default=0)  # Guardadas en Mendeley

    # Engagement calculado
    # ===================
    total_social_engagement = Column(
        Integer, default=0
    )  # Suma de todas las métricas sociales
    engagement_velocity = Column(Float)  # Velocidad de crecimiento del engagement

    # Tendencias y predicciones
    # ========================
    trending_score = Column(Float)  # Qué tan "trending" está el artículo
    virality_potential = Column(Float)  # Potencial de volverse viral (0-1)

    # Relación con artículo
    article = relationship("Article", back_populates="metrics")

    # Índices para consultas de métricas
    __table_args__ = (
        Index("idx_article_measured", "article_id", "measured_at"),
        Index("idx_engagement_date", "total_social_engagement", "measured_at"),
    )

    def __repr__(self):
        return f"<ArticleMetrics(article_id={self.article_id}, engagement={self.total_social_engagement})>"


class Source(Base):
    """
    Información sobre cada fuente RSS que monitoreamos.

    Este modelo mantiene el estado y estadísticas de cada fuente,
    como si fuera el expediente de cada uno de nuestros "reporteros"
    automáticos.
    """

    __tablename__ = "sources"

    id = Column(String(50), primary_key=True)  # Mismo ID que en config/sources.py
    name = Column(String(100), nullable=False)
    url = Column(String(500), nullable=False)

    # Configuración de la fuente
    # =========================
    credibility_score = Column(Float, nullable=False)
    category = Column(String(50), nullable=False)
    update_frequency = Column(String(20))  # daily, weekly, etc.

    # Estado de recolección
    # ====================
    status = Column(String(20), default="ACTIVE")  # ACTIVE, COOLDOWN, DEAD
    next_retry_at = Column(DateTime(timezone=True))
    last_checked = Column(DateTime(timezone=True))
    last_successful_check = Column(DateTime(timezone=True))
    last_article_found = Column(DateTime(timezone=True))

    # Estadísticas de performance
    # ==========================
    total_articles_collected = Column(Integer, default=0)
    articles_this_month = Column(Integer, default=0)
    average_articles_per_check = Column(Float, default=0.0)

    # Métricas de calidad
    # ==================
    success_rate = Column(Float, default=1.0)  # % de checks exitosos
    duplicate_rate = Column(Float, default=0.0)  # % de artículos duplicados
    average_article_score = Column(Float)  # Score promedio de artículos de esta fuente

    # Estado técnico
    # =============
    is_active = Column(Boolean, default=True)
    consecutive_failures = Column(Integer, default=0)
    error_message = Column(Text)  # Último error encontrado

    # Supresión automática y monitoreo avanzado
    # =========================================
    suppressed_until = Column(DateTime(timezone=True))
    suppression_reason = Column(Text)
    auto_suppressed = Column(Boolean, default=False)
    dq_consecutive_anomalies = Column(Integer, default=0)
    last_canary_check = Column(DateTime(timezone=True))
    last_canary_status = Column(String(20))

    # Blacklist management
    # ====================
    blacklisted = Column(Boolean, default=False)
    blacklisted_at = Column(DateTime(timezone=True))
    blacklist_reason = Column(Text)

    # Configuración específica por fuente
    # ===================================
    custom_config = Column(JSON)  # Configuraciones especiales para esta fuente

    # Metadatos HTTP para caching condicional
    feed_etag = Column(String(512))
    feed_last_modified = Column(String(100))

    def __repr__(self):
        return f"<Source(id='{self.id}', name='{self.name}', active={self.is_active})>"


class ScoreLog(Base):
    """
    Log histórico de scores y cambios en el algoritmo.

    Esto es crucial para entender cómo evoluciona nuestro sistema
    y para hacer análisis retrospectivos. Es como mantener un diario
    de todas las decisiones que toma nuestro algoritmo.
    """

    __tablename__ = "score_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    article_id = Column(Integer, ForeignKey("articles.id"), nullable=False)

    # Información del scoring
    # ======================
    score_version = Column(String(10), nullable=False)  # Versión del algoritmo usado
    calculated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    # Componentes del score
    # ====================
    source_credibility_score = Column(Float)
    recency_score = Column(Float)
    content_quality_score = Column(Float)
    engagement_score = Column(Float)

    # Score final y razón
    # ==================
    final_score = Column(Float, nullable=False)
    score_explanation = Column(JSON)  # Explicación detallada del score

    # Context del cálculo
    # ==================
    algorithm_weights = Column(JSON)  # Pesos usados en este cálculo
    external_factors = Column(JSON)  # Factores externos que influyeron

    __table_args__ = (
        Index("idx_score_logs_article_latest", "article_id", "calculated_at"),
    )

    def __repr__(self):
        return f"<ScoreLog(article_id={self.article_id}, score={self.final_score}, version='{self.score_version}')>"


class SystemConfig(Base):
    """
    Configuración del sistema almacenada en base de datos.

    Esto nos permite cambiar configuraciones sin reiniciar el sistema
    y mantener un historial de cambios. Es como el panel de control
    central que se puede ajustar dinámicamente.
    """

    __tablename__ = "system_config"

    id = Column(Integer, primary_key=True, autoincrement=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(JSON, nullable=False)

    # Metadatos del cambio
    # ===================
    created_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    description = Column(Text)  # Descripción de qué controla esta configuración
    category = Column(String(50))  # Categoría de configuración

    def __repr__(self):
        return f"<SystemConfig(key='{self.key}', category='{self.category}')>"


# Tablas de linaje durable (Plan 060 / Fase 3a)
# ==============================================
# Cinco tablas nuevas, puramente aditivas: registran la historia de
# ejecuciones de workflow, decisiones editoriales e intentos de
# publicación. Nada en el código actual las lee ni las escribe todavía
# (eso es la Fase 3b) — esta fase solo define el esquema.

# Plan 060 / Fase 4a: 'completed' se renombró a 'succeeded' (cero filas de
# producción tenían ese valor al momento del cambio — la Fase 3a nunca llegó
# a escribir en esta tabla, confirmado consultando data/news_v3.db) y se
# agregaron 'queued' e 'interrupted'. La nueva migración de esta fase
# Plan 190: f190a1b2c3d4_publication_image_wait.py es la dueña actual
# de mantener esta tupla en paridad con models.py, igual que a4d9a4ba00aa lo
# es para PUBLICATION_ATTEMPT_STATE_VALUES. La copia congelada en
# effe4ec70d6d queda como snapshot histórico y no se toca.
WORKFLOW_RUN_STATUS_VALUES = (
    "queued",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
    "waiting_for_image",
)
_WORKFLOW_RUN_STATUS_CHECK = "status IN ({})".format(
    ", ".join(f"'{v}'" for v in WORKFLOW_RUN_STATUS_VALUES)
)
# Valor "en curso" — sigue siendo el mismo valor único que antes de la Fase
# 4a, sin cambios (no confundir con WORKFLOW_RUN_QUEUEABLE_STATUSES abajo).
WORKFLOW_RUN_ACTIVE_STATUS = "running"
# Conjunto de estados que bloquean una segunda colección concurrente: una
# fila 'queued' (encolada pero aún no arrancada) debe bloquear tanto como
# una 'running' — Plan 060 / Fase 4a, spec.md Design §1. Usado solo por la
# condición del índice único parcial de abajo.
WORKFLOW_RUN_QUEUEABLE_STATUSES = ("queued", WORKFLOW_RUN_ACTIVE_STATUS)
_WORKFLOW_RUN_QUEUEABLE_STATUS_CHECK = "status IN ({})".format(
    ", ".join(f"'{v}'" for v in WORKFLOW_RUN_QUEUEABLE_STATUSES)
)


class WorkflowRun(Base):
    """Una fila por ejecución de pipeline (recolección, refinería, etc.).

    Registro de linaje durable. Desde la Fase 4a, `CollectionRunWorkflow`
    (`news_collector/logic/workflows/collection_run_workflow.py`) es el
    único escritor real de esta tabla para `run_type='collection'` — ver
    ese módulo para el ciclo de vida completo (queued → running →
    succeeded/failed/cancelled/interrupted).
    """

    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    run_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)

    # Clave de idempotencia opcional provista por el llamador (o generada
    # por el servidor) para el chequeo de single-flight — única junto con
    # run_type solo mientras la fila está queued/running (ver el índice
    # parcial abajo); una vez terminada la fila, la clave puede reusarse.
    idempotency_key: Mapped[str | None] = mapped_column(String(255))

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Actualizado periódicamente mientras la fila está 'running' — una fila
    # 'running' cuyo heartbeat_at es más viejo que el lease timeout (o NULL,
    # nunca latió) es candidata a recuperación de lease expirado.
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Nombre no-reservado: "metadata" está reservado por Declarative
    # (ver el mismo patrón en Article.article_metadata más arriba).
    run_metadata: Mapped[Any | None] = mapped_column(JSON)

    error_code: Mapped[str | None] = mapped_column(String(100))
    error_detail: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(_WORKFLOW_RUN_STATUS_CHECK, name="ck_workflow_runs_status"),
        CheckConstraint(
            "status != 'waiting_for_image' OR run_type = 'publication'",
            name="ck_workflow_runs_image_wait_publication",
        ),
        Index("ix_workflow_runs_run_type", "run_type"),
        # "Una sola colección activa": único entre las filas que cumplen el
        # predicado (run_type='collection' AND status IN queueable). Entre
        # esas filas run_type es siempre 'collection' (constante), así que
        # el único sobre esa columna limita el conjunto filtrado a lo sumo 1
        # fila. Ampliado en la Fase 4a de solo 'running' a 'queued'/'running'
        # (una solicitud encolada pero aún no arrancada también debe
        # bloquear). Mismo patrón que uq_articles_content_hash en
        # 2447e261ecf4_consolidate_refinery_schema.py.
        Index(
            "uq_workflow_runs_one_active_collection",
            "run_type",
            unique=True,
            sqlite_where=text(
                f"run_type = 'collection' AND {_WORKFLOW_RUN_QUEUEABLE_STATUS_CHECK}"
            ),
        ),
        # Idéntico al anterior pero para run_type='publication' (Fase 4c):
        # una sola corrida de "Refinar y Publicar" activa a la vez — el
        # RefineryEngine clona el repo destino en un directorio compartido y
        # abre un PR; dos corridas concurrentes se corromperían. Independiente
        # del guard de colección.
        Index(
            "uq_workflow_runs_one_active_publication",
            "run_type",
            unique=True,
            sqlite_where=text(
                f"run_type = 'publication' AND {_WORKFLOW_RUN_QUEUEABLE_STATUS_CHECK}"
            ),
        ),
        # Idempotencia: dentro de un mismo run_type, una idempotency_key no
        # puede repetirse mientras haya una fila queued/running con esa
        # clave — un reintento con la misma clave debe toparse con la
        # colección ya en curso en vez de arrancar una segunda. Una vez que
        # la fila termina, la clave queda libre para el próximo run.
        Index(
            "uq_workflow_runs_idempotency_key_active",
            "run_type",
            "idempotency_key",
            unique=True,
            sqlite_where=text(
                f"idempotency_key IS NOT NULL AND {_WORKFLOW_RUN_QUEUEABLE_STATUS_CHECK}"
            ),
        ),
    )

    def __repr__(self):
        return f"<WorkflowRun(id={self.id}, run_type='{self.run_type}', status='{self.status}')>"


WORKFLOW_STAGE_ATTEMPT_STATUS_VALUES = ("running", "completed", "failed", "skipped")
_WORKFLOW_STAGE_ATTEMPT_STATUS_CHECK = "status IN ({})".format(
    ", ".join(f"'{v}'" for v in WORKFLOW_STAGE_ATTEMPT_STATUS_VALUES)
)


class WorkflowStageAttempt(Base):
    """Append-only: una fila por ejecución de una etapa dentro de un run."""

    __tablename__ = "workflow_stage_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    workflow_run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workflow_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    stage_name: Mapped[str] = mapped_column(String(100), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Código de error estable (p.ej. "editorial_v2_incomplete"), no una
    # descripción libre — misma convención que GeneratedArticleValidationError.
    error_code: Mapped[str | None] = mapped_column(String(100))
    details: Mapped[Any | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            _WORKFLOW_STAGE_ATTEMPT_STATUS_CHECK,
            name="ck_workflow_stage_attempts_status",
        ),
        Index(
            "ix_workflow_stage_attempts_workflow_run_id",
            "workflow_run_id",
        ),
        Index("ix_workflow_stage_attempts_stage_name", "stage_name"),
        UniqueConstraint(
            "workflow_run_id",
            "stage_name",
            "attempt_number",
            name="uq_workflow_stage_attempts_run_stage_attempt",
        ),
    )

    def __repr__(self):
        return (
            f"<WorkflowStageAttempt(id={self.id}, "
            f"workflow_run_id={self.workflow_run_id}, stage_name='{self.stage_name}')>"
        )


EDITORIAL_DECISION_TYPE_VALUES = ("auditor", "critic")
_EDITORIAL_DECISION_TYPE_CHECK = "decision_type IN ({})".format(
    ", ".join(f"'{v}'" for v in EDITORIAL_DECISION_TYPE_VALUES)
)
EDITORIAL_DECISION_OUTCOME_VALUES = ("pass", "fail", "accept", "reject")
_EDITORIAL_DECISION_OUTCOME_CHECK = "outcome IN ({})".format(
    ", ".join(f"'{v}'" for v in EDITORIAL_DECISION_OUTCOME_VALUES)
)


class EditorialDecision(Base):
    """Append-only: una fila por decisión de política editorial.

    ``article_id`` es nullable a propósito: EditorialAuditor puede auditar
    (y por lo tanto producir una decisión) antes de que exista una fila
    numérica de Article — ver refinery_engine.py's
    ``_schedule_optional_audit``/``_record_audit_status``, donde
    ``article_numeric_id: int | None`` se deja en ``None`` cuando
    ``int(article_id)`` falla y el registro se omite silenciosamente en
    ese caso (líneas ~640, ~711, ~719).
    """

    __tablename__ = "editorial_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    article_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("articles.id", ondelete="RESTRICT")
    )
    decision_type: Mapped[str] = mapped_column(String(50), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    details: Mapped[Any | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            _EDITORIAL_DECISION_TYPE_CHECK, name="ck_editorial_decisions_decision_type"
        ),
        CheckConstraint(
            _EDITORIAL_DECISION_OUTCOME_CHECK, name="ck_editorial_decisions_outcome"
        ),
        Index("ix_editorial_decisions_article_id", "article_id"),
        Index("ix_editorial_decisions_decision_type", "decision_type"),
    )

    def __repr__(self):
        return (
            f"<EditorialDecision(id={self.id}, article_id={self.article_id}, "
            f"decision_type='{self.decision_type}', outcome='{self.outcome}')>"
        )


PUBLICATION_ATTEMPT_STATE_VALUES = ("PUBLISHING", "PR_CREATED", "REJECTED", "COMPLETED")
_PUBLICATION_ATTEMPT_STATE_CHECK = "state IN ({})".format(
    ", ".join(f"'{v}'" for v in PUBLICATION_ATTEMPT_STATE_VALUES)
)


class PublicationAttemptRecord(Base):
    """Una fila por intento de publicación.

    Nombrado ``PublicationAttemptRecord`` (no ``PublicationAttempt`` ni
    ``PublicationAttemptSummary``) a propósito, para no colisionar con
    ``news_collector.contracts.publication_validation.PublicationAttemptSummary``
    (el contrato Pydantic de serialización a archivo de un intento) ni con
    ``RefineryEngine.publication_attempts_dir`` (el directorio de archivos
    JSON de snapshot actual). Esta tabla es un concepto distinto — el
    registro durable de historial en base de datos — que una fase futura
    (3b o posterior) podrá unificar con esos dos, no esta.

    ``state`` refleja el vocabulario ya en uso en
    ``article_metadata["publication"]["state"]`` (ver
    ``article_repository.py:mark_article_published`` y sus vecinos
    ``reject_publication_attempts``/``complete_publication_attempts``) para
    los valores ``PR_CREATED``/``REJECTED``/``COMPLETED``. ``PUBLISHING``
    (Plan 060 / Fase 3c) es vocabulario nuevo sin equivalente legado: cubre
    la ventana entre "publicación iniciada" y "PR creado" que
    ``mark_article_publishing``/``PROrchestrator.attempt_recovery`` ya
    manejan sobre ``article_metadata`` directamente, no bajo la clave
    ``publication``.
    """

    __tablename__ = "publication_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    article_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("articles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    refinery_id: Mapped[str] = mapped_column(String(100), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    pr_url: Mapped[str | None] = mapped_column(String(500))
    branch_name: Mapped[str | None] = mapped_column(String(255))

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    details: Mapped[Any | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            _PUBLICATION_ATTEMPT_STATE_CHECK, name="ck_publication_attempts_state"
        ),
        Index("ix_publication_attempts_article_id", "article_id"),
        Index("ix_publication_attempts_refinery_id", "refinery_id"),
        Index("ix_publication_attempts_state", "state"),
    )

    def __repr__(self):
        return (
            f"<PublicationAttemptRecord(id={self.id}, article_id={self.article_id}, "
            f"state='{self.state}')>"
        )


PUBLICATION_EVENT_TYPE_VALUES = ("pr_created", "check_passed", "deployed", "rejected")
_PUBLICATION_EVENT_TYPE_CHECK = "event_type IN ({})".format(
    ", ".join(f"'{v}'" for v in PUBLICATION_EVENT_TYPE_VALUES)
)


class PublicationEvent(Base):
    """Append-only: log de eventos de transición de estado de un intento
    de publicación. Hoy el sistema solo conserva el estado *actual* (en
    ``article_metadata["publication"]``) — esta tabla es el primer log
    real de eventos que existe para este dominio.
    """

    __tablename__ = "publication_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    publication_attempt_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("publication_attempts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    details: Mapped[Any | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            _PUBLICATION_EVENT_TYPE_CHECK, name="ck_publication_events_event_type"
        ),
        Index(
            "ix_publication_events_publication_attempt_id",
            "publication_attempt_id",
        ),
        Index("ix_publication_events_event_type", "event_type"),
    )

    def __repr__(self):
        return (
            f"<PublicationEvent(id={self.id}, "
            f"publication_attempt_id={self.publication_attempt_id}, "
            f"event_type='{self.event_type}')>"
        )


WEBHOOK_RECEIPT_STATUS_VALUES = ("received", "processed", "failed")
_WEBHOOK_RECEIPT_STATUS_CHECK = "status IN ({})".format(
    ", ".join(f"'{v}'" for v in WEBHOOK_RECEIPT_STATUS_VALUES)
)


class WebhookReceipt(Base):
    """Append-only receipt of one inbound frontend webhook delivery.

    Plan 060 / Phase 5a: the delivery is persisted *before* processing so a
    crash or a lost response no longer discards the callback. ``delivery_key``
    is unique (a replay returns the stored result), ``attempts`` counts
    processing attempts, and ``status='failed'`` plus ``error`` keeps a
    processing exception operator-visible instead of swallowed.
    """

    __tablename__ = "webhook_receipts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    delivery_key: Mapped[str] = mapped_column(String(200), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[Any] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="received")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    result: Mapped[Any | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            _WEBHOOK_RECEIPT_STATUS_CHECK,
            name="ck_webhook_receipts_status",
        ),
        Index(
            "uq_webhook_receipts_delivery_key",
            "delivery_key",
            unique=True,
        ),
        Index(
            "ix_webhook_receipts_status_received_at",
            "status",
            "received_at",
        ),
    )

    def __repr__(self):
        return (
            f"<WebhookReceipt(id={self.id}, event_type='{self.event_type}', "
            f"status='{self.status}', attempts={self.attempts})>"
        )


WEBHOOK_PULL_STATUS_VALUES = ("received", "processing", "processed", "failed")
_WEBHOOK_PULL_STATUS_CHECK = "status IN ({})".format(
    ", ".join(f"'{value}'" for value in WEBHOOK_PULL_STATUS_VALUES)
)


class WebhookPullCursor(Base):
    """Durable high-water mark for one hosted receipt inbox."""

    __tablename__ = "webhook_pull_cursors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    endpoint_key: Mapped[str] = mapped_column(String(500), nullable=False)
    after_id: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        Index("uq_webhook_pull_cursors_endpoint", "endpoint_key", unique=True),
    )


class WebhookPullReceipt(Base):
    """Durable local staging record for one receipt read from a hosted inbox.

    Raw data stays local while the row is pending/failed. After successful
    application, only metadata remains; the event itself is already retained
    in ``webhook_receipts`` by the real handler.
    """

    __tablename__ = "webhook_pull_receipts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    endpoint_key: Mapped[str] = mapped_column(String(500), nullable=False)
    remote_id: Mapped[int] = mapped_column(Integer, nullable=False)
    delivery_key: Mapped[str | None] = mapped_column(String(200))
    event_type: Mapped[str | None] = mapped_column(String(50))
    payload: Mapped[Dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="received")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[float | None] = mapped_column(Float)
    lease_token: Mapped[str | None] = mapped_column(String(32))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            _WEBHOOK_PULL_STATUS_CHECK,
            name="ck_webhook_pull_receipts_status",
        ),
        UniqueConstraint(
            "endpoint_key", "remote_id", name="uq_webhook_pull_receipts_source_id"
        ),
        Index(
            "ix_webhook_pull_receipts_pending",
            "endpoint_key",
            "status",
            "last_attempt_at",
        ),
    )


READER_REPORT_STATUS_VALUES = (
    "new",
    "triaged",
    "accepted",
    "rejected",
    "duplicate",
    "no_action",
)
_READER_REPORT_STATUS_CHECK = "status IN ({})".format(
    ", ".join(f"'{value}'" for value in READER_REPORT_STATUS_VALUES)
)

READER_RESOLUTION_STATUS_VALUES = ("unresolved", "resolved", "ambiguous")
_READER_RESOLUTION_STATUS_CHECK = "resolution_status IN ({})".format(
    ", ".join(f"'{value}'" for value in READER_RESOLUTION_STATUS_VALUES)
)

READER_DECISION_VALUES = ("accepted", "rejected", "duplicate", "no_action")
_READER_DECISION_CHECK = "decision IN ({})".format(
    ", ".join(f"'{value}'" for value in READER_DECISION_VALUES)
)


class ReaderReport(Base):
    """One reader-submitted report (plan 185).

    Contact data is deliberately *not* stored here: it lives only in
    :class:`ReaderReportContact`, so deleting/purging contact details leaves
    the report body and editorial history intact. Identity fields
    (``resolution_status``/``resolved_refinery_id``/``resolved_content_sha256``)
    are server-resolved, never reader-supplied.
    """

    __tablename__ = "reader_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Intake delivery key/hash — a replay of the same delivery must not
    # create a second report.
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)

    # When the reader submitted the report (Worker record ``submitted_at``),
    # distinct from ``created_at`` (reconciliation time). Plan 186.
    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    problem_type: Mapped[str] = mapped_column(String(40), nullable=False)
    article_url: Mapped[str | None] = mapped_column(String(2000))
    description: Mapped[str | None] = mapped_column(Text)
    content_snippet: Mapped[str | None] = mapped_column(Text)
    evidence_url: Mapped[str | None] = mapped_column(String(2000))
    tech_browser: Mapped[str | None] = mapped_column(String(200))
    tech_os: Mapped[str | None] = mapped_column(String(200))

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="new")
    resolution_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="unresolved"
    )
    resolved_refinery_id: Mapped[str | None] = mapped_column(String(100))
    resolved_content_sha256: Mapped[str | None] = mapped_column(String(64))
    resolution_reason: Mapped[str | None] = mapped_column(String(200))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    # Set when the contact row is purged; the report itself stays.
    contact_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    contact = relationship(
        "ReaderReportContact",
        back_populates="report",
        cascade="all, delete-orphan",
        uselist=False,
    )
    decisions = relationship(
        "ReaderReportDecision",
        back_populates="report",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(_READER_REPORT_STATUS_CHECK, name="ck_reader_reports_status"),
        CheckConstraint(
            _READER_RESOLUTION_STATUS_CHECK,
            name="ck_reader_reports_resolution_status",
        ),
        Index(
            "uq_reader_reports_idempotency_key",
            "idempotency_key",
            unique=True,
        ),
        Index("ix_reader_reports_status", "status"),
        Index("ix_reader_reports_resolution_status", "resolution_status"),
        Index(
            "ix_reader_reports_resolved_refinery_id",
            "resolved_refinery_id",
        ),
    )

    def __repr__(self):
        return (
            f"<ReaderReport(id={self.id}, problem_type='{self.problem_type}', "
            f"status='{self.status}', resolution_status='{self.resolution_status}')>"
        )


class ReaderReportContact(Base):
    """Private contact channel for one report — never duplicated on the report.

    One row per report (unique ``report_id``). Purging contact data means
    deleting this row (and stamping ``ReaderReport.contact_purged_at``);
    ``email`` must never be copied into logs, decisions, or the report body.
    """

    __tablename__ = "reader_report_contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("reader_reports.id", ondelete="CASCADE"),
        nullable=False,
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    report = relationship("ReaderReport", back_populates="contact")

    __table_args__ = (
        Index(
            "uq_reader_report_contacts_report_id",
            "report_id",
            unique=True,
        ),
    )

    def __repr__(self):
        return f"<ReaderReportContact(id={self.id}, report_id={self.report_id})>"


class ReaderReportDecision(Base):
    """One editorial decision/closure record for a reader report."""

    __tablename__ = "reader_report_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("reader_reports.id", ondelete="CASCADE"),
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    correction_summary: Mapped[str | None] = mapped_column(Text)
    publication_ref: Mapped[str | None] = mapped_column(String(200))
    deploy_evidence: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Plan 187: set by a ``duplicate`` decision; plain integer, NO FK —
    # the engine never deletes reports (audit tables outlive them), and
    # cascade semantics are deliberately out of plan 187's one-column
    # scope (referential integrity is enforced by the repository's
    # existence check before the row is written).
    duplicate_of_report_id: Mapped[int | None] = mapped_column(Integer)

    report = relationship("ReaderReport", back_populates="decisions")

    __table_args__ = (
        CheckConstraint(
            _READER_DECISION_CHECK, name="ck_reader_report_decisions_decision"
        ),
        Index("ix_reader_report_decisions_report_id", "report_id"),
    )

    def __repr__(self):
        return (
            f"<ReaderReportDecision(id={self.id}, report_id={self.report_id}, "
            f"decision='{self.decision}')>"
        )


class PublishedPostRecord(Base):
    """Plan 252: the study identity of every post the site publishes.

    The backend used to forget what it published: the study's DOI is resolved
    at publication time and lived only in the frontend markdown, and the
    article row's state does not reliably say "published" (legacy ids,
    reprocessed rows). This registry is the backend's own record, synced from
    the frontend ``main`` and written when a PR is created, so the candidate
    list can exclude a study that is already told.
    """

    __tablename__ = "published_posts"

    slug: Mapped[str] = mapped_column(String(300), primary_key=True)
    refinery_id: Mapped[str | None] = mapped_column(String(50))
    # Numeric refinery_id when it names an article row (legacy ids do not).
    article_id: Mapped[int | None] = mapped_column(Integer)
    # published: on the frontend main. in_flight: an open PR; it counts only
    # while its article is publishing or deployed.
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    dois: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    source_texts: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "state IN ('published', 'in_flight')", name="ck_published_posts_state"
        ),
        Index("ix_published_posts_article_id", "article_id"),
    )


# Funciones de utilidad para trabajar con los modelos
# ===================================================


def create_all_tables(engine):
    """
    Crea todas las tablas en la base de datos.
    Esto es como construir físicamente todas las estanterías
    de nuestra biblioteca digital.
    """
    Base.metadata.create_all(engine)
    print("Todas las tablas creadas exitosamente")


def get_model_info():
    """
    Devuelve información sobre todos los modelos definidos.
    Útil para debugging y documentación.
    """
    models = {
        "Article": Article,
        "ArticleMetrics": ArticleMetrics,
        "Source": Source,
        "ScoreLog": ScoreLog,
        "SystemConfig": SystemConfig,
        "WorkflowRun": WorkflowRun,
        "WorkflowStageAttempt": WorkflowStageAttempt,
        "EditorialDecision": EditorialDecision,
        "PublicationAttemptRecord": PublicationAttemptRecord,
        "PublicationEvent": PublicationEvent,
    }

    info = {}
    for name, model in models.items():  # pragma: no branch (fixed non-empty dict)
        info[name] = {
            "table_name": model.__tablename__,
            "columns": [col.name for col in model.__table__.columns],
            "indexes": [idx.name for idx in model.__table__.indexes],
        }

    return info
