# Copy to <client>.backend.hcl. An S3 bucket the client owns, created once by hand with
# versioning on (state is also encrypted by OpenTofu itself before it is written here).
bucket       = "acme-captain-tfstate" # CHANGE
key          = "acme-pilot.tfstate"   # CHANGE: <client>-<environment>
region       = "eu-central-1"         # CHANGE: the bucket's region
encrypt      = true
use_lockfile = true # S3 native state locking
