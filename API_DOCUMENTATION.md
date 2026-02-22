# MamaStoria Comics API Documentation

## Base URL
Development: `http://localhost:8000/api/v1`
Production: `https://nanobanana-backend-1089713441636.us-central1.run.app/api/v1`

## Response Format
Standard response format for all endpoints:

```json
{
  "ok": true,
  "message": "Optional message",
  "data": { ... }
}
```

Error response:
```json
{
  "ok": false,
  "detail": "Error message description"
}
```

---

## 1. Authentication (`/auth`)

### Register
`POST /auth/register`
Create a new user account.

**Body:**
```json
{
  "full_name": "John Doe",
  "phone_number": "+6281234567890",
  "password": "secretpassword",
  "email": "john@example.com",
  "referral_code": "OPTIONAL123"
}
```

### Login
`POST /auth/login`
Login with email/phone and password.

**Body:**
```json
{
  "identifier": "john@example.com", 
  "password": "secretpassword"
}
```
*Note: `identifier` can be email or phone number.*

### Verify OTP
`POST /auth/verify`
Verify phone number/account with OTP.

**Body:**
```json
{
  "phone_number": "+6281234567890",
  "verification_code": "123456"
}
```

### Refresh Token
`POST /auth/refresh`
Get new access token using refresh token.

**Body:**
```json
{
  "refresh_token": "your_refresh_token_string"
}
```

---

## 2. User Profile (`/user` & `/profile`)

### Get Profile
`GET /profile`
(Alias: `GET /user/profile`)
Get current user's profile info, credits, and balance.

**Response:**
```json
{
  "ok": true,
  "data": {
    "id_users": 1,
    "full_name": "John Doe",
    "email": "john@example.com",
    "username": "johndoe",
    "kredit": 100,
    "publish_quota": 5,
    "profile_photo_path": "https://...",
    ...
  }
}
```

### Update Profile Details
`POST /profile/update-details`
(Alias: `POST /user/profile/update-details`)

**Body:**
```json
{
  "full_name": "John Doe Updated",
  "username": "newusername",
  "email": "newemail@example.com"
}
```

### Update Photo
`POST /profile/update-photo`
(Alias: `POST /user/profile/update-photo`)
Upload new profile picture.

**Form Data:**
- `photo`: File (jpg/png/webp)

### Update Credits (Self-Service)
`POST /profile/kredit/subtract`
(Alias: `POST /user/profile/kredit/subtract`)
Deduct credits for usage (e.g. generating AI content).

**Body:**
```json
{
  "amount": 10,
  "description": "Generate Comic Chapter 1"
}
```

---

## 3. Comics (`/comics`)

### List Comics
`GET /comics`
Public list of published comics.

**Query Params:**
- `page`: int (default 1)
- `per_page`: int (default 20)
- `q`: Search query (title/synopsis)
- `genre`: Filter by genre
- `sort_by`: `newest` or `popularity`

### Comic Detail
`GET /comics/show/{id}`
Get full comic details including panels and chapters.

### Create Comic Draft (Step 1)
`POST /comics/story-idea`
Start creating a comic from a story idea.

**Body:**
```json
{
  "story_idea": "A hero saves the world...",
  "page_count": 5,
  "genre_ids": [1, 3],
  "style_id": 2
}
```
**Response:** Returns comic ID and status `PENDING`. Background job generates the script.

### Get Draft Status
`GET /comics/{id}/draft/status`
Check generation status and get draft content.

**Response Data:**
- `status`: `queued`, `processing`, `script_ready`, `rendering`, `completed`
- `panels`: Array of panel objects (images, narration, dialogue)

### Update Summary / Story (Step 2)
`PUT /comics/{id}/summary`
Update the generated story summary/title.

**Body:**
```json
{
  "summary": "Updated summary text..."
}
```

### Choose Characters (Step 3)
`PUT /comics/{id}/characters`
Select/Update characters for the comic.

**Body:**
```json
{
  "character_key": "selected_character_id"
}
```

### Choose Backgrounds (Step 4)
`PUT /comics/{id}/backgrounds`
Select/Update backgrounds.

**Body:**
```json
{
  "background_ids": ["bg_1", "bg_2"]
}
```

### Publish Comic
`POST /comics/{id}/publish`
Make the comic public.

**Body:**
```json
{
  "title": "My Awesome Comic",
  "synopsis": "The full synopsis..."
}
```
*Note: Cover must be rendered before publishing.*

---

## 4. Subscriptions & Payments (`/subscriptions`)

### List Packages
`GET /subscriptions/packages`
List available subscription/credit packages.

### Purchase Package
`POST /subscriptions/purchase`
Initiate a purchase.

**Body:**
```json
{
  "package_id": 1,
  "payment_method": "qris", // Optional
  "callback_url": "https://myapp.com/payment-finish"
}
```
**Response:** Returns `payment_url` (Doku Payment Page).

### Check Payment Status
`GET /subscriptions/payment-status/{invoice_number}`
Check the status of a specific transaction.

---

## 5. Other Modules

### Master Data (`/master-data`)
- `GET /master-data/genres`: List available genres
- `GET /master-data/styles`: List art styles

### Interactions
- `POST /likes/comic/{id}`: Like/Unlike a comic
- `POST /comments/comic/{id}`: Add a comment
- `POST /comics/{id}/share`: Track share count
- `POST /comics/{id}/track-read`: Track view count

### Notifications (`/notifications`)
- `GET /notifications`: List user notifications
- `POST /notifications/read-all`: Mark all as read

