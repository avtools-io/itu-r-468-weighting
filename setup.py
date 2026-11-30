from os import path

from setuptools import find_packages, setup

here = path.abspath(path.dirname(__file__))
version = "3.0.0"
repository = "https://github.com/avtools-io/itu-r-468-weighting"
tag = f"v{version}"

with open(path.join(here, "README.md"), encoding="utf-8") as f:
    long_description = f.read()

# Keep links relative for GitHub branch previews, but give PyPI absolute
# release links when it renders the README outside the repository.
long_description = long_description.replace(
    "](images/",
    f"](https://raw.githubusercontent.com/avtools-io/itu-r-468-weighting/{tag}/images/",
).replace(
    "](docs/",
    f"]({repository}/blob/{tag}/docs/",
)

setup(
    name="itu-r-468-weighting",
    version=version,
    description="ITU-R BS.468-4 audio noise weighting and quasi-peak metering",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url=repository,
    author="Alexis Michaltsis",
    author_email="a.michaltsis@gmail.com",
    license="MIT",
    classifiers=[
        "Intended Audience :: Developers",
        "Topic :: Multimedia :: Sound/Audio :: Analysis",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.9",
    ],
    keywords="ITU-R BS.468-4 SMPTE RP 2054:2010 noise weighting filter",
    packages=find_packages(exclude=["tests"]),
    python_requires=">=3.9",
)
