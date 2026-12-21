"""Include the same prompt templates and defaults in the wheel and source tree."""
from pathlib import Path

from setuptools.command.build_py import build_py


class BuildResources(build_py):
    def run(self):
        super().run()
        dest = Path(self.build_lib) / "optiscout" / "resources"
        self.mkpath(str(dest / "prompts"))
        self.copy_file("config.default.json", str(dest / "config.default.json"))
        for name in Path("prompts").glob("*.md"):
            self.copy_file(str(name), str(dest / name))
