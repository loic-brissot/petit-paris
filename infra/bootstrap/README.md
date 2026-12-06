# infra/bootstrap

One-time account setup, applied by an **admin** profile. Creates:

- `petit-paris-tfstate-<account>`: Terraform state bucket (versioned, encrypted, TLS-only, S3-native locking)
- GitHub Actions OIDC provider
- `petit-paris-boundary`: permissions boundary for every role the project creates
- `petit-paris`: least-privilege role that applies `infra/prod`, assumable by the operator(s)

## First apply (state bucket does not exist yet)

```bash
export AWS_PROFILE=personal-admin
printf 'terraform {\n  backend "local" {}\n}\n' > backend_override.tf  # local state for the first apply
terraform init && terraform apply
cp backend.hcl.example backend.hcl                              # fill in the account id
rm backend_override.tf terraform.tfstate*
terraform init -backend-config=backend.hcl -migrate-state
```

## Later changes

```bash
AWS_PROFILE=personal-admin terraform init -backend-config=backend.hcl
AWS_PROFILE=personal-admin terraform apply
```

Widen the `petit-paris` role here (and only here) when a milestone needs new services. Keep each
widening in its own file and inline policy, e.g. `feeds.tf` (M1 live feeds: Lambda, EventBridge
Scheduler, CloudWatch Logs and alarms, SNS, all scoped to `petit-paris-*`) and `guard.tf` (M2 kill
switch: read the CloudFront egress metric). The boundary in `iam.tf` caps what project roles can do.
