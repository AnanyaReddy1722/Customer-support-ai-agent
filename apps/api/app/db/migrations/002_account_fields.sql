-- 002: fields the support agent may update (see account-security policy).
ALTER TABLE customers ADD COLUMN IF NOT EXISTS billing_contact_email TEXT;
UPDATE customers SET billing_contact_email = email WHERE billing_contact_email IS NULL;
