-- Add is_private column to comics table
-- This allows users to mark comics as private (not visible to public)

ALTER TABLE comics ADD COLUMN is_private BOOLEAN DEFAULT FALSE NOT NULL;

-- Create index for faster filtering of public comics
CREATE INDEX idx_is_private ON comics(is_private);

-- Update statistics
ANALYZE TABLE comics;

SELECT 'Migration completed: Added is_private column to comics table' AS status;
