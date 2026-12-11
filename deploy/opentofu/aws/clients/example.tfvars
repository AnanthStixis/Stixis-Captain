# Copy to <client>.tfvars. Never put state_passphrase here: pass it as
# TF_VAR_state_passphrase from the client's vault.
account_id  = "123456789012"     # CHANGE: the client's AWS account
client      = "acme"             # CHANGE: short code
environment = "pilot"            # pilot | prod
region      = "eu-central-1"     # CHANGE: the client's region
vpc_cidr    = "10.40.0.0/16"     # must not overlap connected networks
admin_cidrs = ["203.0.113.0/24"] # CHANGE: admin / VPN ranges

# Production: a standby database in another zone, bigger nodes.
# postgres_multi_az  = true
# node_instance_type = "m6i.2xlarge"
