# Creative Corner: Simple Guide to the Website and Admin Panel

*Updated 6 December 2026*

Creative Corner is an online gift shop with two parts: the **website**, where customers shop, and the **admin panel**, where the shop team runs the business.

- **Part 1, the website**, explains what a customer sees and can do.
- **Part 2, the admin panel**, explains every section the team uses, one by one, each with a short example.

No technical knowledge is needed. The examples use made-up customers and products, such as "Riya" and a "Diwali Gift Hamper", so you can picture how each part works.

---

## Part 1: The website (what customers see)

The website is the shop window. Anyone can browse and add items to a cart. To place an order, a customer must create an account and confirm their email.

### 1. Home page and top bar

The home page shows featured categories, products and any running festival sale. The top bar holds the logo, a search box, **Shop**, **Bulk orders**, a heart icon (wishlist), a bag icon (cart, with a number showing how many items are in it) and the account button.

> **Example:** Riya opens the site and sees "Diwali Festive Sale" on the home page. The bag icon shows **2**, so she knows two items are already in her cart.

### 2. Browsing and search

Customers can open a category (for example "Hampers" or "Packaging") or type in the search box. The results can be filtered and sorted, for example by price.

> **Example:** Riya types "hamper" and sees every hamper in the shop. She sorts by "Price: low to high".

### 3. Product page

Each product has its own page with photos, description, price, any discount, and how many are left. Some products come in options (for example size or colour). Customers can also read reviews here.

> **Example:** The "Diwali Gift Hamper" page shows ₹1,499 crossed out and ₹1,199 in its place (the sale price), "Only 4 left", and three 5-star reviews.

### 4. Cart

The cart lists everything the customer picked. They can change quantities, remove items, add **gift wrap** (₹49) with a gift note, and apply a **coupon code**. **Delivery is free on orders of ₹999 or more**; below that, a standard delivery charge (normally ₹79) is added.

> **Example:** Riya's cart totals ₹1,199. She adds gift wrap with the note "Happy Diwali, Mom!" and enters coupon DIWALI10, which takes 10% off. Delivery is free because her order is over ₹999.

### 5. Checkout and payment

At checkout the customer picks a saved address or types a new one, then chooses how to pay:

- **Pay online** (UPI, card, net banking) through Razorpay, the payment company the site uses.
- **Cash on Delivery (COD)**, only if the shop has allowed COD for that PIN code. The customer must also enter a one-time code sent to their email. COD is available only for orders between ₹199 and ₹5,000, and not for customized items.

Once checkout starts, the items are **held for 10 minutes**, so nobody else can buy the last piece while the customer pays. If payment isn't completed in that time, the items go back on sale.

> **Example:** Riya lives at PIN 411001, which the shop allows for COD. She picks COD, types the 6-digit code from her email, and her order is confirmed.

### 6. My account

Customers can update their name and phone, save addresses, change their password, download a copy of their data, or delete their account.

> **Example:** Riya saves two addresses, "Home" and "Office", so next time she picks one with a single click.

### 7. My orders, invoices and cancelling

The orders page shows every order and its current status (for example Confirmed, Packed, Shipped, Delivered), with a tracking link once shipped. Customers can download a **GST invoice** and cancel an order while it is still Confirmed or Processing, that is, before the team starts packing it.

> **Example:** Riya sees her order is "Shipped", clicks the tracking link, and downloads the invoice PDF for her records.

### 8. Returns

Within **7 days of delivery**, a customer can ask to return an order. They pick a reason, write details and can attach a photo. The shop team then reviews the request (see Part 2, "Returns & reviews").

> **Example:** Arjun's mug arrived broken. He requests a return, chooses "Damaged", and uploads a photo of the crack.

### 9. Wishlist and reviews

Customers can save products to their wishlist (the heart icon) to buy later. After buying, they can write a review with a star rating. Reviews appear on the site only after the team approves them.

> **Example:** Riya hearts a "Brass Diya Set" to buy next week. Arjun writes a 4-star review of his scented candle.

### 10. Bulk and corporate orders

Businesses can fill in a form to ask for a large order, for example 200 gift boxes with their company logo. The shop team sees it in the admin panel and replies.

> **Example:** A company asks for 150 Diwali hampers with its logo on the box, for delivery by 25 October.

### 11. Help, privacy and login safety

There are pages for help, the privacy notice and the grievance contact. For safety, customers confirm their email when they sign up, can reset a forgotten password by email, and an account is locked for 15 minutes after 10 wrong passwords in a row.

> **Example:** Riya forgets her password, clicks "Forgot password", and sets a new one from the link in her email.

---

## Part 2: The admin panel (for the shop team)

The admin panel is the shop's back office. It is separate from the website: open **yourwebsite/admin-panel/login/** and sign in with a staff email and password. Customers cannot open it. The menu on the left lists the sections, and a red number next to a section shows how many items need attention.

### Who can see what

Each staff member has a role, and the role decides which sections they see.

| Role | What they do | Sections they can open |
| --- | --- | --- |
| Super admin | The owner. Full control, including adding staff | Everything |
| Store admin | Runs the shop day to day | Everything except Staff access |
| Merchandiser | Looks after products and offers | Dashboard, Products, Categories, Offers & coupons |
| Fulfillment | Packs and ships orders | Dashboard, Orders |

> **Example:** Suresh packs parcels, so he gets the Fulfillment role. He sees only the Dashboard and Orders, and cannot change prices.

### 1. Dashboard

The first screen after signing in: a quick health check of the shop. It shows today's orders and sales, open orders waiting to be packed, number of products and customers, pending returns, reviews and bulk inquiries, recent orders, products running low on stock, and whether COD is on.

> **Example:** At 10 am the owner sees "Orders today: 12, Revenue today: ₹18,400", 5 orders waiting to pack, and a warning that "Brass Diya Set" has only 3 left.

### 2. Orders

Every customer order, with filters by status. Open an order to see the customer, address, items, payment and full history. Staff move each order forward step by step:

1. **Confirmed**: payment received (or COD verified).
2. **Processing / Packing**: the team is preparing the parcel. A **packing slip** can be printed.
3. **Shipped**: the courier name, tracking (AWB) number and tracking link must be entered. The customer then sees the tracking link.
4. **Out for delivery**, then **Delivered**. For COD orders, Delivered also marks the order as paid, and the GST invoice is saved.

If the courier brings a parcel back undelivered, mark it **RTO** (returned to origin). **Cancelling** an order puts the items back in stock and, for online payments, refunds the customer automatically. The panel only allows sensible steps: for example, a delivered order cannot be cancelled.

> **Example:** Riya's order #CC1042 is Confirmed. Suresh packs it, prints the packing slip, marks it Packing, then Shipped with "Delhivery, AWB 123456789" and the tracking link. Two days later he marks it Delivered.

### 3. Products

Add, edit, hide or bring back products. Each product has a name, category, photos (image links), description, MRP and selling price, stock quantity, a low-stock alert level, GST rate and HSN code, and weight and size for shipping. Optional extras:

- **Variants**, such as size or colour, each with its own stock.
- **Bulk prices**, for example a lower price per piece when buying 50 or more.
- **Minimum order quantity**.
- Flags such as fragile, perishable, customized, or not returnable.

Products can also be **exported** to a spreadsheet and **imported** back (CSV or Excel), useful for updating many prices at once. Hiding a product removes it from the website without deleting it.

> **Example:** The merchandiser adds "Scented Candle Jar" at MRP ₹599, selling price ₹449, stock 40, alert level 5, GST 18%. When stock drops to 5, it shows in the dashboard's low-stock list.

### 4. Categories

The groups products are sorted into on the website, such as Hampers, Diyas and Packaging. Categories can be added, renamed or hidden.

> **Example:** Before Christmas the team adds a "Christmas Gifts" category, then hides it in January.

### 5. Offers & coupons

Three ways to give discounts:

- **Sales events (campaigns)**: a discount on chosen products or categories between a start and end date, with optional banners for desktop and mobile. For safety, the system never discounts more than 60% or below a product's cost price unless an admin overrides it.
- **Bundles**: a discount when chosen products are bought together.
- **Coupons**: a code customers type at checkout. Settings include percent or flat amount, minimum order value, maximum discount, start and end dates, total uses allowed and uses per customer.

Each offer can be switched on or off at any time.

> **Example:** The team creates a "Diwali Festive Sale": 20% off the Hampers category from 20 to 31 October, with a banner. They also create coupon WELCOME100: ₹100 off orders above ₹999, once per customer.

### 6. Returns & reviews

Return requests from customers arrive here in three steps:

1. **New requests**: read the reason, view the photo, then **Approve** or **Reject**, with an optional note to the customer.
2. **Approved, awaiting check**: when the item comes back and passes a quality check, click **Received & QC passed: refund**. The stock goes back up, and online payments are refunded automatically. COD refunds are marked "refund due" and must be paid by hand, for example by bank transfer.
3. **Recently closed**: a history of finished returns.

The same page lists new **reviews**. Click **Publish** to show a review on the website, or **Reject** to hide it.

> **Example:** Arjun's broken-mug request arrives with a photo. The admin approves it. When the mug comes back, they click "Received & QC passed" and his ₹399 is refunded to his card.

### 7. Bulk inquiries

Requests sent from the website's bulk-order form. Staff can read the details (quantity, budget, date, branding wishes), add notes, and update the status as they follow up: **New, Contacted, Quoted, Won or Closed**.

> **Example:** The company asking for 150 logo hampers appears here. The admin calls them, sends a quote and marks the inquiry "Quoted".

### 8. COD settings

Controls Cash on Delivery. There is one main switch for the whole shop, and a list of allowed PIN codes. A customer can choose COD only when the switch is **ON** and their PIN code is in the list. Online payment works everywhere. PIN codes can be added many at a time, paused or deleted.

> **Example:** The shop delivers COD only in Pune for now, so the admin pastes "411001, 411002, 411004". A customer in Mumbai (400001) sees only "Pay online". During a courier strike, the admin turns the main switch OFF and nobody can choose COD.

### 9. Branding

Upload the shop **logo** (shown at the top and bottom of the website and in the admin panel) and the **favicon** (the small icon in the browser tab). PNG, JPG, WEBP and GIF are accepted. Without a logo, the text logo "creative corner." is shown. Either image can be replaced or removed at any time.

> **Example:** A designer sends a new logo. The admin uploads it on the Branding page, and it appears across the whole website within about 30 seconds.

### 10. Analytics & GST

Sales reports: revenue, orders and best-selling products over time, all in Indian time. The **GST register** lists the tax on every invoice for a chosen month, split into CGST and SGST (sales inside Maharashtra) or IGST (sales to other states), ready for the accountant.

> **Example:** On 5 November the owner opens the GST register for October and sends the figures to the accountant for the monthly GST return.

### 11. Audit trail

An automatic diary of important actions: who did what, and when. Examples are price changes, order status changes, refunds, COD changes and staff changes. Nothing can be edited here; it is for checking only.

> **Example:** A hamper's price looks wrong. The owner checks the audit trail and sees that a staff member changed it yesterday at 4:12 pm, so they can ask why.

### 12. Staff access (Super admin only)

Add team members by name, email, phone and role. Each new person gets an email invite to set their own password; the link works for 24 hours. Here you can also change someone's role or switch off their access. Any change signs that person out everywhere at once.

> **Example:** A new packer, Meena, joins. The owner adds her as Fulfillment, and she sets her password from the invite email. When she leaves, the owner switches off her access, and she is signed out immediately.

---

## Everyday checklist for the shop team

A few minutes each morning keeps the shop running smoothly.

1. Open the **Dashboard** and check new orders, low-stock warnings and the red counts in the menu.
2. In **Orders**, pack and ship confirmed orders, entering the courier and tracking number for each.
3. In **Returns & reviews**, answer new return requests and publish or reject new reviews.
4. In **Bulk inquiries**, reply to new business requests and update their status.
5. Restock or hide products that are running low.
6. Before a festival, set up the sale in **Offers & coupons** and check the **COD settings** PIN list.
7. At the start of each month, send the **GST register** for the last month to the accountant.

**Remember:** never share staff passwords. Give each person their own login with the right role, and switch off access when someone leaves.
