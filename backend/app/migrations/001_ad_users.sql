-- Accounts that sign in with Active Directory. ad_guid stays the same when a person is renamed.
ALTER TABLE users ADD COLUMN source TEXT NOT NULL DEFAULT 'local' CHECK (source IN ('local','ad'));
ALTER TABLE users ADD COLUMN ad_guid TEXT UNIQUE;
