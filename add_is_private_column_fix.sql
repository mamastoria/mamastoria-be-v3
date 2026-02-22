-- Add is_private column to comics table if it doesn't exist
-- This script fixes the issue where private comics still appear in published section

ALTER TABLE comics 
ADD COLUMN IF NOT EXISTS is_private BOOLEAN DEFAULT FALSE NOT NULL;

-- Create index for faster filtering
CREATE INDEX IF NOT EXISTS idx_is_private ON comics(is_private);

-- Verify the column was created
SELECT column_name, data_type, is_nullable, column_default 
FROM information_schema.columns 
WHERE table_name = 'comics' AND column_name = 'is_private';

-- Check the index
SELECT indexname FROM pg_indexes WHERE tablename = 'comics' AND indexname = 'idx_is_private';

-- Count comics by privacy status
SELECT 
  COUNT(*) as total_comics,
  SUM(CASE WHEN is_private = FALSE THEN 1 ELSE 0 END) as public_comics,
  SUM(CASE WHEN is_private = TRUE THEN 1 ELSE 0 END) as private_comics
FROM comics;
