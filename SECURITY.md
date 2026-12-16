# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's private
vulnerability reporting on this repository: **Security**, then **Report a
vulnerability**. Include the version, the steps to reproduce, and what an attacker
could do.

## Design boundaries

These are the guarantees the app is built to keep. A way to break one of them is a
vulnerability.

- The app sends only read-only AWS API calls from a fixed table, and never reads
  secret values or object data.
- The app never executes code from the repository under review.
- Review evidence stays in the local review folder. Only redacted issue text leaves
  the machine, and only when the user sets a GitHub target.
- The pinned upstream review procedure is used only when every file matches its
  pinned git hash.

## Handling review output

Review folders hold account IDs, resource names and unfixed weaknesses of the
reviewed workload. Treat them as confidential. Do not commit them to a repository.
