"""One bounded turn at a time. A shared ledger governs every resident."""

import json
from pydantic import ValidationError

from .models import Decision
from .provider import BedrockProvider, DemoProvider
from .store import Denied, Store


class Engine:
    def __init__(self, store: Store, provider=None):
        self.store = store
        self.settings = store.settings
        self.provider = provider

    def tick(self):
        owner = self.store.lease()
        reservation = None
        settled = False
        inference_started = False
        agent = {"id": "", "world_id": ""}
        try:
            agent = self.store.next_agent()
            self.store.attempted(agent["id"])  # Preflight failures must not starve other residents.
            self.store.expire_proposals()
            observation = self.store.observation(agent)
            context = (
                observation["self"]["world_id"],
                observation["world"]["revision"],
                observation["self"]["version"],
            )
            if self.settings.mode == "demo":
                decision = DemoProvider().decide(agent, observation)
            else:
                provider = self.provider or BedrockProvider(self.settings)
                request = provider.request(observation)
                count = self.store.provider_call(agent["id"], context, owner, lambda: provider.count(request))
                reservation = self.store.reserve(
                    count + self.settings.max_output_tokens,
                    provider.cost(count, self.settings.max_output_tokens),
                    lease_owner=owner,
                )

                # Retries are disabled to avoid duplicate charged calls.
                def generate():
                    nonlocal inference_started
                    inference_started = True
                    return provider.generate(request)

                response = self.store.provider_call(agent["id"], context, owner, generate)
                self.store.settle(
                    reservation,
                    response.input_tokens + response.output_tokens,
                    provider.cost(response.input_tokens, response.output_tokens),
                )
                settled = True
                if len(response.text) > 100_000:
                    raise ValueError("Model response too large")
                decision = Decision.model_validate_json(response.text)
            result = self.store.apply(
                agent["id"],
                decision,
                lease_owner=owner,
                expected_context=(
                    observation["self"]["world_id"],
                    observation["world"]["revision"],
                    observation["self"]["version"],
                ),
            )
            return result | {"mode": self.settings.mode}
        except Denied:
            raise
        except (ValidationError, ValueError, json.JSONDecodeError):
            self.store.event(
                "rejected",
                "Invalid model decision or usage; no world changes applied",
                agent["id"],
                agent["world_id"],
            )
            raise Denied("Invalid model response; check model compatibility and limits") from None
        except Exception:
            # Raw provider errors can contain requests/secrets. Never persist or broadcast them.
            self.store.event(
                "error",
                "Provider operation failed; uncertain inference is charged at its reserved maximum",
                agent["id"],
                agent["world_id"],
            )
            raise Denied(
                "Provider operation failed; check credentials, model access, region and CountTokens support"
            ) from None
        finally:
            try:
                if reservation and not settled:
                    if inference_started:
                        self.store.settle(reservation)
                    else:
                        self.store.settle(reservation, tokens=0, cost=0)
            finally:
                self.store.release(owner)
