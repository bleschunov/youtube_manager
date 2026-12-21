# The manifest is the source of truth after import

YouTube is authoritative only while manifests are first generated from it. From then on the manifest owns intent (texts, covers, access, release date) and changes reach YouTube through a plan and an apply, as in Terraform; YouTube stays authoritative for facts it alone knows (upload ID, processing status, whether a video is out).

Edits made in YouTube Studio are reported as drift and never overwritten automatically: a person chooses which side wins.

## Consequences

- Approval is explicit. For existing uploads it is merging the pull request that shows the plan; for a new upload it is a "yes" to the plan in chat.
- The tool cannot delete a video from YouTube. Removing a manifest is not a request to delete.
- YouTube's Test & Compare has no known public API, so tests are started in Studio and recorded in the manifest. Apply skips title and cover while a test runs.
