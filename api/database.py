"""Connection URL handling shared by the app and scripts."""


def normalize_url(url: str) -> str:
    """Accept the PostgreSQL URL forms that Neon and Vercel hand out, and select the installed psycopg2 driver."""
    for prefix in ('postgres://', 'postgresql+psycopg://', 'postgresql://'):
        if url.startswith(prefix):
            url = 'postgresql+psycopg2://' + url[len(prefix):]
            break
    # channel_binding is not a valid SQLAlchemy/psycopg2 parameter
    return url.replace('channel_binding=require&', '').replace('&channel_binding=require', '').replace('?channel_binding=require', '')
