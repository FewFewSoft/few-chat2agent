# Playground

## Purpose

Use an isolated host for experiments and testing.

## Activation

- Require explicit PLAYGROUND activation. Confirm missing SSH destination and sudo authorization.

## Rules

- Use existing SSH access with host verification. Exclude sensitive data and production credentials. Respect worker restrictions.
- Limit privileged actions to authorized playground work. Never clean up unless requested.

## Workflow

- Include destination, sudo permission, scope and local repository declarations in the handoff.
- Require access verification before use. Report permission issues and created resources.
- Within scope, allow dependency installation, Docker, environment setup and integration or end-to-end testing.
