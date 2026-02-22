# Commission System Implementation

## Overview
Implementasi sistem komisi untuk memberikan reward kepada creator ketika komik mereka dibaca oleh user lain.

## Business Logic

### Tarif & Komisi
- **Tarif Baca**: 1 token per baca (untuk baca kedua dan seterusnya)
- **Komisi Author**: 0.25 token (25% dari tarif baca)
- **Pembacaan Pertama**: GRATIS (untuk encourage discovery)

### Rules
1. ✅ **Prevent Self-Commission**: User tidak dapat komisi dari membaca komik sendiri
2. ✅ **First Read Free**: Pembacaan pertama tidak dikenakan biaya
3. ✅ **Subsequent Reads Charged**: Pembacaan kedua dan seterusnya dikenakan 1 token
4. ✅ **Insufficient Credits**: Jika kredit user tidak cukup, hanya tracking view yang dicatat (tidak ada error)

## Technical Implementation

### 1. Database Schema
**New Table: `credit_transactions`**
```sql
CREATE TABLE credit_transactions (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id_users) ON DELETE CASCADE,
    comic_id INTEGER REFERENCES comics(id) ON DELETE SET NULL,
    amount NUMERIC(12, 2) NOT NULL,
    type VARCHAR(50) NOT NULL,  -- 'credit', 'debit', 'topup', 'withdraw', etc.
    description TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX ix_credit_transactions_user_id ON credit_transactions(user_id);
CREATE INDEX ix_credit_transactions_comic_id ON credit_transactions(comic_id);
CREATE INDEX ix_credit_transactions_type ON credit_transactions(type);
CREATE INDEX ix_credit_transactions_created_at ON credit_transactions(created_at);
```

### 2. New Model
**File**: `app/models/analytics.py`
- `CreditTransaction`: Model untuk tracking semua transaksi kredit

### 3. Updated Service
**File**: `app/services/comic_service.py`
- **Method**: `track_comic_read()`
- **Logic Flow**:
  1. Increment `comic.total_views`
  2. Check if first read (create `ComicView` record)
  3. If NOT first read AND reader != author:
     - Check reader has >= 1 token
     - Deduct 1 token from reader
     - Record debit transaction
     - Add 0.25 token commission to author
     - Record commission record
     - Record credit transaction

### 4. Migration
**File**: `alembic/versions/20260121172638_add_credit_transactions_table.py`
```bash
# Run migration
alembic upgrade head
```

## API Endpoints (No Changes Required)
Existing endpoint `/comics/{id}/read` sudah menggunakan `ComicService.track_comic_read()` sehingga logic commission otomatis aktif.

## Frontend Changes (Already Done)
✅ Commission screen updated to show token-based system
✅ Display formula: "Komisi = 0.25 × tarif layanan"
✅ Withdrawal modal updated for token-based cashout

## Testing Checklist
- [ ] First read is free (no deduction)
- [ ] Second read charges 1 token
- [ ] Author receives 0.25 token commission
- [ ] Self-read does not generate commission
- [ ] Insufficient credits logs warning but allows view tracking
- [ ] Commission appears in commission list
- [ ] Credit transactions recorded correctly
- [ ] Author kredit balance updated correctly

## Future Enhancements
1. **Dynamic Pricing**: Allow creator to set custom read price
2. **Tiered Commission**: Different commission rates based on creator tier
3. **Bundle Pricing**: Discount for reading multiple comics
4. **Subscription Model**: Unlimited reads for subscribers
5. **Analytics Dashboard**: Show commission earnings over time

## Notes
- Commission system is non-blocking - if credit deduction fails, view tracking still succeeds
- All amounts use `Decimal` type for precision
- Timezone-aware timestamps for accurate analytics
- Cascade deletes ensure data integrity
