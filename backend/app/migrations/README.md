# Database changes

`schema.sql` is the first version of the tables. Do not edit it once the application is installed anywhere:
an existing table is skipped, so the change would never arrive.

For every later change add a new file here, numbered in order, for example `001_device_color.sql`:

```sql
ALTER TABLE devices ADD COLUMN color TEXT NOT NULL DEFAULT '';
```

`update.sh` runs each new file exactly once, in a transaction. Never change a file that was already released.
Servers are updated one at a time on the same database, so a change must also work with the previous version:
add columns with a default, and drop or rename only in a later release.
