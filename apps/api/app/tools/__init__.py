from app.tools.account import UpdateAccountField
from app.tools.customer import GetBillingHistory, VerifyCustomer
from app.tools.policy_search import SearchPolicies
from app.tools.refund import IssueRefund
from app.tools.registry import ToolRegistry
from app.tools.ticket import CreateEscalationTicket


def build_registry() -> ToolRegistry:
    return ToolRegistry(
        [
            VerifyCustomer(),
            SearchPolicies(),
            GetBillingHistory(),
            IssueRefund(),
            UpdateAccountField(),
            CreateEscalationTicket(),
        ]
    )


__all__ = ["ToolRegistry", "build_registry"]
