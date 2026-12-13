# Payments API, generator, settlement/recon/gate jobs: the application DSN only.
path "secret/data/settlesafe/db" {
  capabilities = ["read"]
}

# D5: short-lived Postgres users for the payments-api (database secrets engine).
path "database/creds/settlesafe-app" {
  capabilities = ["read"]
}
