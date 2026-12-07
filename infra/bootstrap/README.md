# infra/bootstrap

One-time account setup. Creates:

- `petit-paris-tfstate-<account>`: Terraform state bucket (versioned, encrypted, TLS-only, S3-native locking)
- GitHub Actions OIDC provider
- `petit-paris-boundary`: permissions boundary for every role the project creates
- `petit-paris-operator`: IAM user for the project, no console password, no access key in Terraform.
  It can only assume the two roles below (and rotate its own key and MFA device, with MFA)
- `petit-paris`: least-privilege role that applies `infra/prod`
- `petit-paris-admin`: role that applies **this** stack (IAM on `petit-paris`, the boundary, the operator
  user and the OIDC provider, plus the state bucket). It cannot modify itself, and `petit-paris` is denied
  every action on it, so only an account admin can change it (break-glass, see below)

Both roles trust `petit-paris-operator` only with an MFA-backed session (`aws:MultiFactorAuthPresent`,
age under 36 h). No general-purpose admin profile is needed after the migration.

## Day to day

```bash
bash infra/login.sh                       # asks for an MFA code, session lasts 12 h (DURATION=129600 for 36 h)
cd infra/bootstrap
AWS_PROFILE=petit-paris-admin terraform init -backend-config=backend.hcl
AWS_PROFILE=petit-paris-admin terraform plan -out=tfplan   # review, then:
AWS_PROFILE=petit-paris-admin terraform apply tfplan
```

When commands fail with `ExpiredToken`, run `bash infra/login.sh` again.

`~/.aws/config` (account id in `<account-id>`, from `terraform output` or `aws sts get-caller-identity`):

```ini
[profile petit-paris-operator-longterm]
region = eu-west-3

[profile petit-paris-operator]
region = eu-west-3

[profile petit-paris]
role_arn = arn:aws:iam::<account-id>:role/petit-paris
source_profile = petit-paris-operator
region = eu-west-3

[profile petit-paris-admin]
role_arn = arn:aws:iam::<account-id>:role/petit-paris-admin
source_profile = petit-paris-operator
region = eu-west-3
```

`~/.aws/credentials` holds the long-term key under `[petit-paris-operator-longterm]` (step 3 below) and
`login.sh` rewrites `[petit-paris-operator]` (temporary session). Nothing secret goes in the repo.

## Migration from a general admin user (once, run by the user)

Before M2.1, a general-purpose admin IAM user (`<admin-user>`, profile `<admin-profile>`) applied this
stack and was the `source_profile` of `petit-paris`. Do this in order, in `infra/bootstrap`:

1. **Last apply with the admin profile.** The temporary `legacy_operator_arns` keeps it in the trust of
   `petit-paris` (no MFA) until step 6, so nothing breaks half-way:
   ```bash
   export AWS_PROFILE=<admin-profile>
   terraform init -backend-config=backend.hcl
   terraform plan -out=tfplan -var 'legacy_operator_arns=["arn:aws:iam::<account-id>:user/<admin-user>"]'
   terraform apply tfplan
   ```
   It adds the operator user, its policy, the `petit-paris-admin` role and its policy, and updates the
   `petit-paris` trust policy and its policy (explicit deny on the admin role).
2. **Enable a virtual MFA device** for the operator (still with the admin profile; the operator may not enrol
   one without MFA). Scan the QR code in an authenticator app:
   ```bash
   aws iam create-virtual-mfa-device --virtual-mfa-device-name petit-paris-operator \
     --outfile /tmp/qr.png --bootstrap-method QRCodePNG && open /tmp/qr.png
   aws iam enable-mfa-device --user-name petit-paris-operator \
     --serial-number arn:aws:iam::<account-id>:mfa/petit-paris-operator \
     --authentication-code1 <code> --authentication-code2 <next code>
   rm /tmp/qr.png
   ```
3. **Create the operator's access key** into the long-term profile, without printing it:
   ```bash
   aws iam create-access-key --user-name petit-paris-operator --query AccessKey --output json \
     | python3 -I -c 'import json,sys; k=json.load(sys.stdin); print("\n[petit-paris-operator-longterm]\naws_access_key_id = "+k["AccessKeyId"]+"\naws_secret_access_key = "+k["SecretAccessKey"])' \
     >> ~/.aws/credentials
   ```
4. Put the `~/.aws/config` profiles above in place (`petit-paris` now uses `source_profile =
   petit-paris-operator`), then `unset AWS_PROFILE` and `bash infra/login.sh`.
5. **Check both roles** (the admin plan must refresh cleanly and show no changes; repeat the `-var` from
   step 1, since the legacy trust is still in place):
   ```bash
   AWS_PROFILE=petit-paris aws sts get-caller-identity        # assumed-role/petit-paris/...
   AWS_PROFILE=petit-paris-admin aws sts get-caller-identity  # assumed-role/petit-paris-admin/...
   (cd infra/bootstrap && AWS_PROFILE=petit-paris-admin terraform plan \
     -var 'legacy_operator_arns=["arn:aws:iam::<account-id>:user/<admin-user>"]')
   (cd infra/prod && AWS_PROFILE=petit-paris terraform plan)  # no changes
   ```
6. **Drop the legacy trust**: `AWS_PROFILE=petit-paris-admin terraform apply` without the `-var`
   (plan, review, apply). From now on `<admin-user>` cannot assume `petit-paris`.
7. **Deactivate, do not delete**, the admin user's access key
   (`aws iam update-access-key --user-name <admin-user> --access-key-id <id> --status Inactive`,
   or in the console) and remove the admin profile if it is only used for this project.
   Keep that user's console sign-in as the break-glass: nothing but an account admin can change
   `petit-paris-admin`, a lost MFA device, or a lost operator key.

Rotating the operator key later needs no admin: with a live session, `aws iam create-access-key
--user-name petit-paris-operator`, replace the long-term profile, then delete the old key. Changing the
MFA device needs the current one (or the break-glass).

## First apply of a fresh account (state bucket does not exist yet)

An account admin runs this once; afterwards follow the migration steps 2 to 5.

```bash
export AWS_PROFILE=<an admin profile>
printf 'terraform {\n  backend "local" {}\n}\n' > backend_override.tf  # local state for the first apply
terraform init && terraform apply
cp backend.hcl.example backend.hcl                              # fill in the account id
rm backend_override.tf terraform.tfstate*
terraform init -backend-config=backend.hcl -migrate-state
```

## Widening the roles

Widen the `petit-paris` role here (and only here) when a milestone needs new services. Keep each
widening in its own file and inline policy, e.g. `feeds.tf` (M1 live feeds: Lambda, EventBridge
Scheduler, CloudWatch Logs and alarms, SNS, all scoped to `petit-paris-*`) and `guard.tf` (M2 kill
switch: read the CloudFront egress metric). The boundary in `iam.tf` caps what project roles can do.

`petit-paris-admin` (in `access.tf`) is scoped to what this stack manages. If a new bootstrap resource
needs more rights, an account admin adds them to that role first (it cannot widen itself).
