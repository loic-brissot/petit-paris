# ---------------------------------------------------------------------------------------------
# Project-only AWS access (M2.1 I1): one IAM user, two roles, MFA everywhere.
#
#   petit-paris-operator (user, no console, key created by hand, never in state)
#     -> petit-paris        applies infra/prod        (iam.tf)
#     -> petit-paris-admin  applies infra/bootstrap   (this file)
#
# Both roles trust the operator only with an MFA-backed session. petit-paris-admin cannot modify
# itself, and the petit-paris role is denied every action on it, so only an account admin (console,
# break-glass) can change it.
# ---------------------------------------------------------------------------------------------

locals {
  operator_name       = "petit-paris-operator"
  operator_mfa_serial = "arn:${local.partition}:iam::${local.account_id}:mfa/${local.operator_name}"
  operator_arn        = "arn:${local.partition}:iam::${local.account_id}:user/${local.operator_name}"
  mfa_max_age         = 129600 # 36 h, the longest session infra/login.sh can request
  tfstate_arn         = "arn:${local.partition}:s3:::${local.state_bucket}"
  oidc_github_arn     = "arn:${local.partition}:iam::${local.account_id}:oidc-provider/token.actions.githubusercontent.com"
}

resource "aws_iam_user" "operator" {
  name = local.operator_name
  # No login profile (no console) and no access key here: both would put secrets in state.
}

data "aws_iam_policy_document" "operator" {
  statement {
    sid     = "AssumeProjectRoles"
    actions = ["sts:AssumeRole"]
    resources = [
      "arn:${local.partition}:iam::${local.account_id}:role/petit-paris",
      local.admin_role_arn,
    ]
  }

  # Read-only, so the user can see their own key and MFA state.
  statement {
    sid       = "ReadSelf"
    actions   = ["iam:GetUser", "iam:ListAccessKeys", "iam:ListMFADevices"]
    resources = [local.operator_arn]
  }

  # Rotate the key and the MFA device without an admin, but only from an MFA-backed session: a
  # stolen long-term key alone must not be able to enrol its own MFA device or mint a new key.
  statement {
    sid = "RotateOwnKeyAndMfa"
    actions = [
      "iam:CreateAccessKey",
      "iam:DeleteAccessKey",
      "iam:UpdateAccessKey",
      "iam:EnableMFADevice",
      "iam:DeactivateMFADevice",
      "iam:ResyncMFADevice",
    ]
    resources = [local.operator_arn]
    condition {
      test     = "Bool"
      variable = "aws:MultiFactorAuthPresent"
      values   = ["true"]
    }
  }

  statement {
    sid       = "ManageOwnVirtualMfaDevice"
    actions   = ["iam:CreateVirtualMFADevice", "iam:DeleteVirtualMFADevice"]
    resources = [local.operator_mfa_serial]
    condition {
      test     = "Bool"
      variable = "aws:MultiFactorAuthPresent"
      values   = ["true"]
    }
  }
}

resource "aws_iam_user_policy" "operator" {
  name   = "assume-project-roles"
  user   = aws_iam_user.operator.name
  policy = data.aws_iam_policy_document.operator.json
}

# ---------------------------------------------------------------------------------------------
# petit-paris-admin: applies infra/bootstrap. Exactly what bootstrap manages, nothing else.
# ---------------------------------------------------------------------------------------------

data "aws_iam_policy_document" "petit_paris_admin_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "AWS"
      identifiers = [aws_iam_user.operator.arn]
    }
    condition {
      test     = "Bool"
      variable = "aws:MultiFactorAuthPresent"
      values   = ["true"]
    }
    condition {
      test     = "NumericLessThan"
      variable = "aws:MultiFactorAuthAge"
      values   = [tostring(local.mfa_max_age)]
    }
  }
}

resource "aws_iam_role" "petit_paris_admin" {
  name                 = "petit-paris-admin"
  description          = "Applies infra/bootstrap (scoped IAM and state bucket). Cannot modify itself."
  assume_role_policy   = data.aws_iam_policy_document.petit_paris_admin_trust.json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "petit_paris_admin" {
  # Terraform state (backend, lockfile) and the bucket's own settings.
  statement {
    sid       = "StateBucket"
    actions   = ["s3:*"]
    resources = [local.tfstate_arn, "${local.tfstate_arn}/*"]
  }

  # The petit-paris role (write) ...
  statement {
    sid = "ManagePetitParisRole"
    actions = [
      "iam:CreateRole",
      "iam:DeleteRole",
      "iam:UpdateRole",
      "iam:UpdateRoleDescription",
      "iam:UpdateAssumeRolePolicy",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:PutRolePolicy",
      "iam:DeleteRolePolicy",
    ]
    resources = ["arn:${local.partition}:iam::${local.account_id}:role/petit-paris"]
  }

  # ... and read on both roles, so the plan can refresh petit-paris-admin without being able to edit it.
  statement {
    sid = "ReadProjectRoles"
    actions = [
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:ListRoleTags",
    ]
    resources = [
      "arn:${local.partition}:iam::${local.account_id}:role/petit-paris",
      local.admin_role_arn,
    ]
  }

  # The permissions boundary policy.
  statement {
    sid = "ManageBoundary"
    actions = [
      "iam:CreatePolicy",
      "iam:DeletePolicy",
      "iam:GetPolicy",
      "iam:GetPolicyVersion",
      "iam:ListPolicyVersions",
      "iam:CreatePolicyVersion",
      "iam:DeletePolicyVersion",
      "iam:SetDefaultPolicyVersion",
      "iam:TagPolicy",
      "iam:UntagPolicy",
      "iam:ListPolicyTags",
    ]
    resources = [local.boundary_arn]
  }

  # The operator user: manage the user and its policy, read the rest. No access-key or MFA writes.
  statement {
    sid = "ManageOperatorUser"
    actions = [
      "iam:CreateUser",
      "iam:DeleteUser",
      "iam:GetUser",
      "iam:UpdateUser",
      "iam:TagUser",
      "iam:UntagUser",
      "iam:ListUserTags",
      "iam:PutUserPolicy",
      "iam:DeleteUserPolicy",
      "iam:GetUserPolicy",
      "iam:ListUserPolicies",
      "iam:ListAttachedUserPolicies",
      "iam:ListGroupsForUser",
      "iam:ListAccessKeys",
      "iam:ListMFADevices",
      "iam:ListSigningCertificates",
      "iam:ListSSHPublicKeys",
      "iam:ListServiceSpecificCredentials",
      "iam:GetLoginProfile",
    ]
    resources = [local.operator_arn]
  }

  # The GitHub Actions OIDC provider.
  statement {
    sid       = "ManageGithubOidcProvider"
    actions   = ["iam:*OpenIDConnectProvider*"]
    resources = [local.oidc_github_arn]
  }
}

resource "aws_iam_role_policy" "petit_paris_admin" {
  name   = "manage-bootstrap"
  role   = aws_iam_role.petit_paris_admin.id
  policy = data.aws_iam_policy_document.petit_paris_admin.json
}
