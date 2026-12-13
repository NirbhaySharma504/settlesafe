# Jenkins (AppRole via the HashiCorp Vault plugin): CI secrets only, never the database.
path "secret/data/ci/*" {
  capabilities = ["read"]
}
