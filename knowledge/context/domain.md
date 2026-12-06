# Domain brief: how a small Indian truck operator gets paid

For agents, the data generator and the team. The figures are industry and vendor
figures, so use them as directional context and for realistic synthetic data. They
are never something to assert to a shipper.

## Market
- Around 3.5M truck operators run around 12.5M trucks. About 75% of operators own fewer than 5 trucks ([Redseer](https://redseer.com/articles/unlocking-growth-in-indias-fragmented-trucking-sector/)).
- Operators are mostly middle-aged, speak vernacular languages and have limited access to digital tools. The business is cash-heavy. Trucks often wait 24–48 hours for a load.
- Shipper credit runs about 45 days, while fuel, tolls and the driver are paid upfront.

## Money flow
- **Booked through a platform or broker:** about 90% advance at loading and the balance after the POD (Fr8's published policy; not a universal norm). A broker commission ("munshiana") may be cut.
- **Direct corporate shipper (cement, FMCG, fertiliser):** 100% against bill plus POD on credit. **Ramesh's shippers use 30–60 days from bill submission.**
- The bill, or the balance, is released only after the POD reaches the shipper. Manual POD collection delays billing by about 3 weeks (Fleetx, enterprise fleets).

## Documents in real life
- **LR / bilty:** a pre-printed, serially numbered book with 3–4 carbon copies: consignor, consignee, driver/truck, office. Filled in by hand in English, with Kannada or Hindi remarks.
- **LR fields:** transporter name and GSTIN/PAN, LR number and date, from and to, consignor and consignee with their GSTINs, vehicle number, invoice number and value, e-way bill number, packages and description, actual and charged weight, rate and freight, paid / to-pay / to-be-billed, "GST payable by", driver name and phone.
- **POD:** usually the consignee copy of the LR (sometimes the invoice copy), with seal, signature and date. Remarks look like "Recd 598 bags, 2 bags short", "3 bags torn" or "Recd under protest".
- **Remittance:** an SAP-style payment advice listing document number, reference (our bill number), gross, TDS, deduction amount with a short reason, and net. The bank narration reads like `NEFT-UTR…-SHIPPERNAME`.

## Detention
- **Free time:** about 2 hours at each end for light commercial vehicles (LCVs) and up to 4 hours for 32 ft containers. Indian sites average 6–10 hours of waiting per trip.
- **Rates:** often paid at only ₹1,000–1,500 a day and frequently waived. Fr8 argues for ₹1,500–3,000 a day on a rising scale. See `contract.detention.market_norms`.
- **Evidence, strongest first:** gate-in slip or register, weighbridge slip times, consignee signature time on the POD, the driver's timestamped "reached" voice note or message, GPS dwell time. FASTag only corroborates the arrival window.

## Shortage tolerance
- **Cement:** 0.2–0.3% transit loss tolerated by cement-company auditors (vendor-cited). The default is 0.25%.
- **Fertiliser and FMCG:** no authoritative norm. Learn the tolerance per shipper from history.

## Tools operators already use
WhatsApp for everything, UPI or NEFT for payments, and Tally, Vyapar or khata apps for ledgers. The approval flow must work on a phone in WhatsApp. The dashboard is secondary.
