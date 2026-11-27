## ADDED Requirements

### Requirement: A domain label carries no user or password

The registrable-domain label of a strategy outcome metric SHALL be the site of the URL host. A host with no site SHALL be labelled by the host alone, never by the user, the password or the port the URL holds, and a host no site can have SHALL be labelled `other`.

#### Scenario: An address with a user and a password

- **WHEN** a read of `http://user:secret@1.2.3.4/a` is counted
- **THEN** its domain label is `1.2.3.4`
