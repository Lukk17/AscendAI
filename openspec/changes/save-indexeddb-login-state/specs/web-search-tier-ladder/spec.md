## ADDED Requirements

### Requirement: A pinned fetch to a Unicode name connects to its checked address

A curl_cffi hop to a host with characters outside ASCII SHALL be sent to its ASCII name, by the IDNA encoding the address check used, and SHALL be pinned under that name, because libcurl looks up the ASCII name and ignores a pin under the Unicode one. A host with no ASCII form SHALL be refused with `unsafe_uri` before anything is sent. A host-only stored cookie SHALL reach libcurl under that ASCII name.

#### Scenario: A read of a Unicode name

- **WHEN** a read asks for `https://é.com/` and the address check finds an address for it
- **THEN** the request goes to `xn--9ca.com` at that address and libcurl makes no lookup of its own
- **AND** a host-only cookie stored for `xn--9ca.com` goes with it

#### Scenario: A name with no ASCII form

- **WHEN** a hop names a host whose label is too long for an ASCII form
- **THEN** the hop is refused with `unsafe_uri` and nothing is sent
