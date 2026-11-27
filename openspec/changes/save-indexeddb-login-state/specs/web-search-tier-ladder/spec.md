## ADDED Requirements

### Requirement: A pinned fetch to a Unicode name connects to its checked address

Every pinned fetch SHALL check its first address and each redirect location in the form a browser reaches, the host in the ASCII form of the Unicode domain mapping that keeps `ß` and `ς`, and SHALL send and pin the hop under that name, because libcurl looks up that name and ignores a pin under another. A host with no such form SHALL be refused with `unsafe_uri` before anything is sent. A host-only stored cookie SHALL reach libcurl under that name.

#### Scenario: A read of a Unicode name

- **WHEN** a read asks for `https://é.com/` and the address check finds an address for it
- **THEN** the request goes to `xn--9ca.com` at that address and libcurl makes no lookup of its own
- **AND** a host-only cookie stored for `xn--9ca.com` goes with it

#### Scenario: A name with a sharp s

- **WHEN** a read asks for `https://faß.de/`, or for the same name in capitals or with a full width full stop
- **THEN** the address check is made for `xn--fa-hia.de`, the name Chromium, Camoufox and libcurl reach, never for `fass.de`
- **AND** a redirect to `//ςa.com/next` is checked as `xn--a-xmb.com`

#### Scenario: A name with no ASCII form

- **WHEN** a hop names a host whose label is too long for an ASCII form
- **THEN** the hop is refused with `unsafe_uri` and nothing is sent
