# db-migrate Job: superuser DSN (DDL, role management) + the app user's credentials it (re)creates.
path "secret/data/settlesafe/pg-superuser" {
  capabilities = ["read"]
}
path "secret/data/settlesafe/db" {
  capabilities = ["read"]
}
