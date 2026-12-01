# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Repository scaffold: integration skeleton with a minimal config flow
  (TCP port, common address), diagnostics, and an empty
  Home Assistant independent protocol package `iec104proto`.
- Tooling: ruff, mypy (strict), pytest with
  pytest-homeassistant-custom-component, pre-commit.
- GitHub Actions: CI (ruff, mypy, pytest with coverage gate), hassfest,
  HACS validation.
- Issue and pull request templates, contributing guide.
