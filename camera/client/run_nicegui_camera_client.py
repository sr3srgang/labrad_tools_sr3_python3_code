from camera.client import nicegui_camera_client


if __name__ == '__main__':
    nicegui_camera_client.ui.run(
        host='0.0.0.0',
        port=nicegui_camera_client.PORT,
        reload=False,
        title='Horizontal MOT Camera',
    )
