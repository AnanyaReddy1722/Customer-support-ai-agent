---
id: account-security
title: Account Security and Identity Verification
doc_type: policy
tiers: [all]
effective_date: 2026-03-01
version: "2.3"
---

# Account Security and Identity Verification

## Identity Verification for Support

Before discussing account details, billing, refunds or making any change to an account, support must verify the customer's identity. Verification requires **both** the account email address and the 4-digit support PIN shown in Settings > Security > Support PIN. Support must never read a PIN back to the customer or reveal whether a specific email address has an account.

If verification fails three times in one conversation, support must stop and offer to create a ticket for the Trust & Safety team.

## Password Reset

Customers reset passwords themselves from the sign-in page using "Forgot password". The reset link is valid for 30 minutes. Support agents cannot set or reveal passwords.

## Two-Factor Authentication (2FA)

2FA can use an authenticator app or a hardware security key. If a customer loses access to their 2FA device they should first use one of their backup codes. If no backup codes are available, a 2FA reset requires a Trust & Safety review: support creates a ticket with category "security" and priority "high". The review takes up to 2 business days and may require a video ID check. Support must never disable 2FA directly.

## Enforced SSO
<!-- tiers: enterprise -->

Enterprise workspaces with SAML SSO enforced cannot use password sign-in. Sign-in issues for SSO users must be resolved by the customer's identity provider administrator. Support can confirm whether SSO enforcement is enabled but cannot bypass it.

## Fields Support May Change

After verification, support may update only these account fields on the customer's request: notification preference (email, sms or none), billing contact email, and display name. Any other change (account owner, primary email, SSO settings, data region) requires a ticket.

## Suspicious Activity

If a customer reports a compromised account, support should advise them to reset their password immediately and revoke all sessions from Settings > Security > Active sessions, then create a ticket with category "security" and priority "urgent".
