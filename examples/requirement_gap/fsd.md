# Retail Banking Portal — Functional Specification

## Customer Login

The login screen accepts email and password.

- Password must be at least 8 characters.
- After 5 failed login attempts the account is locked.

## Funds Transfer

The transfer function accepts an amount and a beneficiary.

- Transfer amount must be greater than 0.
- Daily transfer limit is 10000.
- Transfers of 1000 or more require a one-time password.
- Beneficiary name is optional for a transfer.
