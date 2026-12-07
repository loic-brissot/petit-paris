# infra/prod

Hosting and (from M1) live feeds. Applied through the least-privilege `petit-paris` role created by
`infra/bootstrap`, never with an admin profile. The role is assumed by the `petit-paris-operator` user
with MFA: run `bash infra/login.sh` (asks for a code, session lasts 12 h) whenever a command fails with
`ExpiredToken`. The profiles are in [../bootstrap/README.md](../bootstrap/README.md):

```ini
# ~/.aws/config
[profile petit-paris]
role_arn = arn:aws:iam::<account-id>:role/petit-paris
source_profile = petit-paris-operator
region = eu-west-3
```

```bash
cp backend.hcl.example backend.hcl && cp terraform.tfvars.example terraform.tfvars  # fill in
export AWS_PROFILE=petit-paris
terraform init -backend-config=backend.hcl
terraform apply
```

After the first apply, set the GitHub Actions secrets used by the deploy workflow:

```bash
gh secret set AWS_DEPLOY_ROLE_ARN --body "$(terraform output -raw ci_deploy_role_arn)"
gh secret set WEB_BUCKET          --body "$(terraform output -raw web_bucket)"
gh secret set DISTRIBUTION_ID     --body "$(terraform output -raw distribution_id)"
gh secret set AWS_PUBLISH_ASSETS_ROLE_ARN --body "$(terraform output -raw ci_publish_assets_role_arn)"
```

## Secrets

API keys are **not** managed by Terraform, so their values never reach the state file. Create them
once with an account-admin (break-glass) profile, as an SSM `SecureString` under `/petit-paris/`:

```bash
read -rs PRIM_KEY && aws ssm put-parameter --profile <admin> --region eu-west-3 \
  --name /petit-paris/prod/prim/api-key --type SecureString --value "$PRIM_KEY" && unset PRIM_KEY
```

Only the Lambda that needs a key gets `ssm:GetParameter` on its exact ARN (from M3 for PRIM).
