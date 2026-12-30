ALTER TABLE public.orders
    ADD COLUMN IF NOT EXISTS payment_key text;

CREATE UNIQUE INDEX IF NOT EXISTS orders_payment_key_unique
    ON public.orders (payment_key)
    WHERE payment_key IS NOT NULL;
