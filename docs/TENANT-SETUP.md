# Setting up a new tenant

A tenant is one company. Its users, documents, chats and tickets are kept apart from every other tenant's.

**Use made-up data only.** The app is not yet ready for real company or personal data: backup (story 5.5) and
deployment (5.6) are outstanding. The text of uploaded documents is sent to OpenAI.

## Before you start

- `.env` is filled in, including `HELPDESK_OPENAI_API_KEY` and the `KEYCLOAK_ADMIN_*` login.
- The app is running: `docker compose up --build --wait`
- You run the commands in the project folder. Only someone with that access can create a tenant; there is no
  sign-up page.

## 1. Decide departments and users

Departments control who gets answers from what. A person sees a document only if they share at least one department
with it.

| Decide | Rules |
|---|---|
| Company name | Up to 100 characters. Upper and lower case are treated as the same name. |
| Departments | Codes such as `HR`, `IT`, `FINANCE`: up to 32 characters, starting with a capital letter, then capitals, digits, `_` or `-`. |
| Support address | Where "Ask a person" requests go. |
| Users | At least one. Each needs an email address and at least one department. |
| Administrators | Mark at least one user as admin, or nobody can upload documents. |

## 2. Write the tenant file

Copy `backend/samples/new-tenant.example.json` to `tenants/<company>.json`. The `tenants/` folder is never
committed to git.

```json
{
  "name": "Fernhollow Studios",
  "departments": ["HR", "IT"],
  "support_email": "support@fernhollow.example",
  "users": [
    { "email": "admin@fernhollow.example", "departments": ["HR", "IT"], "admin": true,
      "first_name": "Sam", "last_name": "Rivera" },
    { "email": "employee@fernhollow.example", "departments": ["HR"] }
  ]
}
```

`admin`, `first_name` and `last_name` are optional. Any other field is rejected. Email addresses are stored in lower
case, and each may appear once. Listing an address vouches that it belongs to that person, because "Ask a person"
sends email in their name.

## 3. Create the tenant

```
make new-tenant FILE=tenants/fernhollow.json
```

It prints the new organisation and, for each user, a temporary password:

```
Created organisation Fernhollow Studios (<id>).
admin@fernhollow.example  temporary password: <password>
```

**Copy the passwords now. They are shown once.** Give each one to its owner privately.

## 4. First sign-in

1. Open http://127.0.0.1:3000 (use `127.0.0.1`, not `localhost`) and choose **Sign in**.
2. Enter the email address and temporary password.
3. Choose a new password of at least 12 characters.

## 5. Upload documents

Signed in as an administrator:

1. Open **Documents**.
2. Choose a file. The title is optional (up to 200 characters); without one, the file name is used.
3. Tick the departments that may get answers from it. **With none ticked, nobody gets answers from it.**
4. Choose **Upload**. The status goes from Queued to Processing to Ready.

One file is uploaded at a time. Only Ready documents are used in answers.

## 6. Check it works

1. Sign in as an employee.
2. Ask a question that one of that department's documents answers. The answer should name the document as a source.
3. Ask something no document covers. The assistant should say it does not know.
4. Sign in as someone from another department and ask the first question again. It must not be answered from a
   document their departments do not share.

## Supported documents

| Type | Extension | How headings are found | Notes |
|---|---|---|---|
| PDF | `.pdf` | Guessed from larger or bold text | Must contain real text. Up to 1,000 pages. Answers can cite the page. |
| Word | `.docx` | Paragraphs styled Heading or Title | Tables are read row by row. |
| Text | `.txt` | Lines starting with `#` | Must be UTF-8. |
| Markdown | `.md` | Lines starting with `#` | Must be UTF-8. |

The extension must match what is inside the file.

**Not supported**

- Older Word files (`.doc`), spreadsheets, presentations, web pages and images
- Scanned PDFs (pictures of text): there is no text recognition
- Password-protected PDFs. A PDF that only restricts editing is accepted.
- Word files containing macros

**Not read in Word files:** pictures, page headers and page footers. Text boxes may be missed, so put anything
important in ordinary paragraphs or tables.

**Limits**

| Limit | Value |
|---|---|
| File size | 20 MB |
| Text in one file | 5 million characters |
| Word file when unpacked | 100 MB |
| Time to read one file | 60 seconds |
| Uploads per tenant, replacements included | 100 a day (UTC) |
| Questions per tenant | 5,000 a month |
| Questions per user | 10 a minute, 200 a day |

To see or change a tenant's quota:

```
make quota
make quota TENANT="Fernhollow Studios" QUESTIONS=20000 UPLOADS=500
```

**For better answers:** give each section a clear heading, keep one subject per section, and write rules in full
sentences. Upload only files you trust: a document that states a false rule is believed (see
[SECURITY-REVIEW.md](SECURITY-REVIEW.md)).

## Later changes

| To do this | How |
|---|---|
| Add a user or department | Add it to the tenant file and run `make new-tenant` again. Existing users are left as they are. |
| Change a user's departments or admin role | Not done by the command. Use the Keycloak admin console (below). |
| Reset a password | Admin console: realm `helpdesk`, Users, the user, Credentials, reset as temporary. |
| Update a document | Documents, **Replace file**. The old version is used until the new one is ready. |
| Change who may use a document | Documents, **Change departments**. |
| Remove a document | Documents, **Delete**. This cannot be undone; saved answers that cite it are hidden. |
| Change the support address | There is no command yet. |
| Remove a user or tenant | Disable or delete users in the admin console. There is no command to remove a tenant. |

The Keycloak admin console is at http://127.0.0.1:8080; sign in with the `KEYCLOAK_ADMIN_*` login from `.env`.
A user's `departments` are on their Details tab, and the admin role under Role mapping. The change applies the
next time they sign in. Never change `tenant_id`: it decides which company's data they see.

## If something goes wrong

| What you see | Cause and fix |
|---|---|
| "The tenant file has mistakes" | Fix the fields it lists and run again. Nothing was changed. |
| "... already belongs to another account" | That address is used by another organisation. Use a different one. |
| "Keycloak refused the admin sign-in" | Check the `KEYCLOAK_ADMIN_*` values. They apply from when Keycloak was first started. |
| "Keycloak cannot be reached" | Start the app, then run the command again. It finishes where it stopped. |
| A user's password was never shown | Reset it in the admin console. |
| "No text found" | The PDF is probably a scan. Upload a version with real text. |
| "The file is password-protected" | Remove the password and upload again. |
| "Only PDF, Word (.docx) and text files can be uploaded" | Convert the file; check the extension matches the content. |
| A document stays Queued | Check that the worker is running (`docker compose ps`) and the OpenAI key is set. |

Removing the Keycloak volume deletes every user. Running `make new-tenant` again recreates them with new passwords,
and they no longer see their saved chats.

## Email in development

"Ask a person" email is not delivered. It is caught by a test inbox at http://127.0.0.1:8025.
