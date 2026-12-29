# Retail Banking Portal — Business Requirements

## Customer Login

Customers must sign in with email and password before they can see account balances.

- Password must be at least 8 characters.
- Password must be at least 8 characters.
- After 5 failed login attempts the account is locked.

## Funds Transfer

Customers can transfer money to a saved beneficiary.

- Daily transfer limit is 5000.
- Every successful transfer must send an email notification.
- Transfers of 1000 or more require a one-time password.
- Beneficiary name is required for every transfer.

## Session Management

- Session timeout is 15 minutes of inactivity.

## Non-functional requirements

- Passwords must never be stored in plain text.
- Customer personal data must be encrypted.
- The portal should be fast and user-friendly.
- The login and transfer screens must work in Chrome and on mobile browsers.
