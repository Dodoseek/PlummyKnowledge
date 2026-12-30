from fastapi import APIRouter, Depends

from plummy.api.security import verify_origin
from plummy.api.v1.assistants.router import router as assistants_router
from plummy.api.v1.audit.router import router as audit_router
from plummy.api.v1.auth.oidc import router as oidc_router
from plummy.api.v1.auth.router import router as auth_router
from plummy.api.v1.chat.router import router as chat_router
from plummy.api.v1.connectors.router import router as connectors_router
from plummy.api.v1.conversations.router import router as conversations_router
from plummy.api.v1.data_sources.router import router as data_sources_router
from plummy.api.v1.documents.router import router as documents_router
from plummy.api.v1.embedding_migrations.router import router as embedding_migrations_router
from plummy.api.v1.embedding_profiles.router import router as embedding_profiles_router
from plummy.api.v1.embedding_providers.router import router as embedding_providers_router
from plummy.api.v1.groups.router import router as groups_router
from plummy.api.v1.health.router import router as health_router
from plummy.api.v1.jobs.router import router as jobs_router
from plummy.api.v1.knowledge_bases.router import router as knowledge_bases_router
from plummy.api.v1.mail.router import router as mail_router
from plummy.api.v1.providers.router import router as providers_router
from plummy.api.v1.roles.router import router as roles_router
from plummy.api.v1.setup.router import router as setup_router
from plummy.api.v1.system.router import router as system_router
from plummy.api.v1.usage.limits_router import notifications_router
from plummy.api.v1.usage.limits_router import router as usage_limits_router
from plummy.api.v1.usage.router import router as usage_router
from plummy.api.v1.usage.stats_router import me_router as my_usage_router
from plummy.api.v1.usage.stats_router import router as usage_stats_router
from plummy.api.v1.users.router import router as users_router

# Every state-changing request under /api/v1 must come from a trusted origin (ADR-013 §2).
router = APIRouter(prefix="/v1", dependencies=[Depends(verify_origin)])
router.include_router(health_router)
router.include_router(setup_router)
router.include_router(auth_router)
router.include_router(oidc_router)
router.include_router(users_router)
router.include_router(groups_router)
router.include_router(roles_router)
router.include_router(providers_router)
router.include_router(embedding_profiles_router)
router.include_router(embedding_migrations_router)
router.include_router(embedding_providers_router)
router.include_router(knowledge_bases_router)
router.include_router(documents_router)
router.include_router(data_sources_router)
router.include_router(assistants_router)
router.include_router(conversations_router)
router.include_router(chat_router)
router.include_router(jobs_router)
router.include_router(audit_router)
router.include_router(system_router)
router.include_router(mail_router)
router.include_router(connectors_router)
router.include_router(usage_router)
router.include_router(usage_stats_router)
router.include_router(my_usage_router)
router.include_router(usage_limits_router)
router.include_router(notifications_router)
