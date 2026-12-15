"""Register task-provided skills in Bamboo's cross-agent discovery directory."""

from shlex import quote

from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.installed.acp import AcpAgent


class BambooSkillsAgent(AcpAgent):
    capabilities = AgentCapabilities(atif=True, mcp_servers=True, skills=True)

    async def configure(self, environment):
        await super().configure(environment)
        if self.skills_dir:
            source = quote(self.skills_dir.rstrip("/") + "/.")
            await self.exec_as_agent(
                environment,
                command=f'mkdir -p "$HOME/.agents/skills" && cp -R {source} "$HOME/.agents/skills/"',
            )
