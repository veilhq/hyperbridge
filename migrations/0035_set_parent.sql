-- A set may be a subset of one top-level set; deleting the parent makes its subsets top-level sets.
ALTER TABLE sets ADD COLUMN parent_id INTEGER REFERENCES sets (id) ON DELETE SET NULL;
CREATE INDEX sets_parent ON sets (parent_id);
