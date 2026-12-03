from pathlib import Path

from setuptools import find_packages, setup

BASE_DIR = Path(__file__).resolve().parent
README = BASE_DIR / "README.md"
REQUIREMENTS = BASE_DIR / "requirements.txt"


def read_long_description() -> str:
    if README.exists():
        return README.read_text(encoding="utf-8")
    return ""


def read_requirements() -> list[str]:
    if not REQUIREMENTS.exists():
        return []
    requirements = []
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            requirements.append(line)
    return requirements


setup(
    name="h_waiter",
    version="1.1.0",
    description="h_waiter project",
    long_description=read_long_description(),
    long_description_content_type="text/markdown",
    packages=find_packages(exclude=("tests", "tests.*")),
    include_package_data=True,
    package_data={
        "": ["*.json"],  # This tells it to look for JSONs in any found package
    },
    install_requires=read_requirements(),
    python_requires=">=3.10",
)