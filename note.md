# Notes
## 获取登陆二维码（web端接口）
I fount that the general step to get the QR code for login is to send a GET request to the api 'https://changjiang.yuketang.cn/api/v3/user/login/app-web-pre-info'. The csrftoken used in this api could be obtained from the api 'https://changjiang.yuketang.cn/v/course_meta/user_info'
## 获取登陆二维码（电脑端接口）
该方式获取登陆二维码貌似更加简单。
对于 'https://changjiang.yuketang.cn/api/v3/user/login/pre-info' 接口来说，发送请求，响应如下：

'''json
{
  "code": 0,
  "msg": "",
  "data": {
    "qrContent": "http://weixin.qq.com/q/02ilMZUHCc92_1VBX_NGcY",
    "qrImage": "https://mp.weixin.qq.com/cgi-bin/showqrcode?ticket=gQFH8DwAAAAAAAAAAS5odHRwOi8vd2VpeGluLnFxLmNvbS9xLzAyaWxNWlVIQ2M5Ml8xVkJYX05HY1kAAgTlaf5qAwSAUQEA",
    "token": "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJpZCI6IjJkNzk0ZmIwLTIwNjMtNDQ1NS1hZTEyLTMxNzM3ZTVkNTAxMSIsImlhdCI6MTc5NTA1ODE0OSwiZXhwIjoxNzk1MDU4MjA5fQ.w91vxDwxZFaamnd5Rjq1TsqhZt-AQBDIHdeA5_SxJns"
  }
}
'''
可以直接得到二维码的内容与图像，省去了获取csrftoken的步骤。