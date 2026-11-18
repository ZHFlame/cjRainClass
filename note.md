# Notes
## 获取登陆二维码
I fount that the general step to get the QR code for login is to send a GET request to the api 'https://changjiang.yuketang.cn/api/v3/user/login/app-web-pre-info'. The csrftoken used in this api could be obtained from the api 'https://changjiang.yuketang.cn/v/course_meta/user_info'
