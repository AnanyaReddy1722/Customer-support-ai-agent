---
id: troubleshooting-sign-in
title: Troubleshooting Sign-in Problems
doc_type: troubleshooting
tiers: [all]
effective_date: 2026-04-01
version: "1.1"
---

# Troubleshooting Sign-in Problems

## "Incorrect email or password"

1. Check that Caps Lock is off and the email has no extra spaces.
2. Use "Forgot password" on the sign-in page; the link expires after 30 minutes.
3. If the reset email does not arrive within 5 minutes, check the spam folder and confirm the address is the one on the account.
4. If the workspace uses SSO, sign in with "Continue with SSO" instead of a password.

## Account Locked

After 10 failed sign-in attempts the account is locked for 30 minutes. The lock clears automatically; support cannot unlock it early. Resetting the password does not shorten the lock.

## 2FA Code Rejected

1. Make sure the phone's clock is set to automatic time — authenticator codes depend on accurate time.
2. Wait for a fresh code and enter it within 30 seconds.
3. If the device is lost, use a backup code. Without backup codes a Trust & Safety 2FA reset is needed (see Account Security policy).

## SSO Sign-in Errors
<!-- tiers: enterprise -->

1. "SAML response invalid" usually means the identity provider certificate has expired; the customer's IdP admin must upload the new certificate in Admin Console > Security > SSO.
2. "User not provisioned" means the user is not assigned to the Lumora app in the identity provider.
3. If the IdP is down, workspace owners can use their emergency break-glass account if one was configured.
