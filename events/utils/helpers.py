from email.mime.image import MIMEImage

from django.contrib.staticfiles import finders


def attach_image(email, filename):
    logo_path = finders.find(f'events/images/{filename}.png')
    with open(logo_path, 'rb') as img_file:
        img = MIMEImage(img_file.read())
        img.add_header('Content-ID', f'<{filename}_image>')
        img.add_header('Content-Disposition', 'inline', filename=f'{filename}.png')
        email.attach(img)
