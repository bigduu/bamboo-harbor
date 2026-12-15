"""Harbor 0.28.0 Docker log permissions for separate RewardKit verifiers."""

from harbor.models.task.verifier_mode import resolve_verifier_environment_definition
from harbor.verifier.verifier import Verifier


class SeparateVerifier(Verifier):
    async def verify(self):
        definition = resolve_verifier_environment_definition(self.task.config, self.task.paths, None)
        if definition is None:
            raise RuntimeError("Expected a separate verifier environment")
        # Harbor 0.28.0 omits this argument for verifier plugins.
        self._skip_tests_upload = definition.bundled_tests
        result = await self.environment.exec(
            command="test ! -L /logs && test \"$(stat -c %u /logs)\" = 0 && chmod 0755 /logs",
            user="root",
        )
        if result.return_code:
            raise RuntimeError("Cannot secure verifier log directory")
        return await super().verify()
