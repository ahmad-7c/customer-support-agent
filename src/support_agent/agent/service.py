"""One customer turn: mask, run the agent, un-mask. Never raises to the channel.

Masking happens here, once, before anything reaches the SDK (agent-safety rule 8); the reply is
un-masked only on its way back to the customer. Any failure becomes a short, safe apology that
offers a human, so a channel never shows a stack trace or a half-finished answer.
"""

import logging

import openai
from agents import (
    Agent,
    AgentsException,
    InputGuardrailTripwireTriggered,
    MaxTurnsExceeded,
    OutputGuardrailTripwireTriggered,
    RunConfig,
    Runner,
    Session,
)

from support_agent.agent.context import SupportContext
from support_agent.agent.providers import AllProvidersFailed

logger = logging.getLogger(__name__)

DEFAULT_MAX_TURNS = 6

TOO_LONG_REPLY = (
    "Sorry, that message is too long for me. Could you send a shorter version? "
    "I can also connect you with a human agent."
)
ACTION_REPLY = (
    "I can't make changes to orders myself. A human on our team reviews refunds, "
    "cancellations and address changes; any request I file for you stays pending until they "
    "decide."
)
FAILURE_REPLY = (
    "Sorry, I'm having trouble answering right now. Please try again in a moment, "
    "or I can connect you with a human agent."
)


def _kind(exc: BaseException) -> str:
    """Only the exception type and HTTP status: a provider's error text can echo request data."""
    status = getattr(exc, "status_code", None)
    return f"{type(exc).__name__}, status {status}" if status else type(exc).__name__


class AgentService:
    def __init__(self, agent: Agent[SupportContext], max_turns: int = DEFAULT_MAX_TURNS) -> None:
        self._agent = agent
        self._max_turns = max_turns
        # belt and braces: tracing is also disabled globally when the package is imported
        self._run_config = RunConfig(tracing_disabled=True, trace_include_sensitive_data=False)

    async def reply(self, ctx: SupportContext, text: str, session: Session | None = None) -> str:
        """`session` (M5) gives the model the conversation's earlier, masked turns."""
        masked = ctx.vault.mask(text)
        try:
            result = await Runner.run(
                self._agent,
                masked,
                context=ctx,
                session=session,
                max_turns=self._max_turns,
                run_config=self._run_config,
            )
        except InputGuardrailTripwireTriggered:
            logger.info("conversation %s: input guardrail tripped", ctx.conversation_id)
            return TOO_LONG_REPLY
        except OutputGuardrailTripwireTriggered:
            logger.warning("conversation %s: blocked a completed-action claim", ctx.conversation_id)
            return ACTION_REPLY
        except MaxTurnsExceeded:
            logger.warning("conversation %s: max turns exceeded", ctx.conversation_id)
            return FAILURE_REPLY
        except (AllProvidersFailed, AgentsException, openai.APIError) as exc:
            logger.error("conversation %s: agent run failed (%s)", ctx.conversation_id, _kind(exc))
            return FAILURE_REPLY
        except Exception as exc:  # last line of defence: a channel must never see a traceback
            logger.error("conversation %s: unexpected error (%s)", ctx.conversation_id, _kind(exc))
            return FAILURE_REPLY
        return ctx.vault.unmask(str(result.final_output))
