"""Two geometric examples on the demonstration order. No files outside the database."""

from io import BytesIO

from PIL import Image, ImageDraw

from attachments.inspection import inspect_bytes

from .order_images import add_file, claim


def seed_images(order, actor):
    for selected, name, caption in (
        (True, "shapes", "Example diagram with a blue square and a gold circle."),
        (False, "layout", "Internal layout with a gold circle and a blue square."),
    ):
        canvas = Image.new("RGB", (640, 300), "white")
        draw = ImageDraw.Draw(canvas)
        square, circle = (175, 465) if selected else (465, 175)
        draw.rectangle((square - 95, 55, square + 95, 245), fill="royalblue")
        draw.ellipse((circle - 105, 45, circle + 105, 255), fill="goldenrod")
        output = BytesIO()
        canvas.save(output, format="PNG")
        order.refresh_from_db()
        add_file(
            actor=actor,
            order_id=order.pk,
            shown=claim(actor, order, "add"),
            upload=inspect_bytes(f"example-{name}.png", output.getvalue()),
            caption=caption,
            selected=selected,
        )
