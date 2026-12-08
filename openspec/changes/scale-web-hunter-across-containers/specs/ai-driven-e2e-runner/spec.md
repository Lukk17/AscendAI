## ADDED Requirements

### Requirement: A command inside a service with several copies names the compose service

A spec, template, README step or permission allowlist entry that runs a command inside ascend-web-hunter, or reads its
logs, SHALL use the compose form (`docker compose exec`, `cp`, `logs` or `ps`) with the service name `ascend-web-hunter`,
and `--index <n>` for one copy, never a container name. It SHALL name no `-f` flag, except a `-f` that names
`compose.ascend-web-hunter.yaml` by its path from the current folder while the scraping file runs alone.

#### Scenario: A reviewer searches the suites

- **WHEN** a reviewer searches the e2e suites, their templates and the allowlist section for a `docker exec`, `docker cp`,
  `docker logs` or `docker inspect` that names `ascend-web-hunter`
- **THEN** none is found outside `e2e/testing/runs/`

#### Scenario: A step aimed at one copy

- **WHEN** a step must act on the second of two copies
- **THEN** it uses `docker compose exec --index 2 ascend-web-hunter <command>`

#### Scenario: The scraping file runs alone

- **WHEN** a step runs a command inside ascend-web-hunter while only the project `ascend-scrapper` is up
- **THEN** from the repository root it uses `docker compose -f compose.ascend-web-hunter.yaml exec ascend-web-hunter <command>`
- **AND** from another folder the `-f` names the same file by its path from that folder, such as
  `-f ../../../../compose.ascend-web-hunter.yaml` inside the Bruno collection root
