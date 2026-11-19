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

## 课堂签到
按照博客说明：
抓包分析投屏端的二维码，本质上是一个附带短期时间戳签名的临时进班链接：   'https://changjiang.ykt.io/v2/web/join_lesson?lesson_id=123456&sign=ab8f...&ts=1729158000' 这种扫码机制本质上是给旁听生使用的。

对于已经在选课系统里的正规在读学生，学号本身就在班级学生名单库中。任课老师只要在讲台端点击“开始上课”，服务端对应的课堂记录状态就会立即变更为进行中（status: 1）。  
因此，自动化免扫码入班的逻辑非常清晰：  
1. 客户端冷启动或从后台唤醒时，主动请求 get_user_course_list 获取当前课程表； 
2. 过滤出状态为正在上课（status == 1）的进行中课堂； 
3. 直接使用本地持久化的 session_key 换取课堂凭据一键入班。

但似乎我的抓包与博客使用的接口不同。博客提供的信息中使用的均为v2接口，而我获取的均为v3接口。  
在目前的分析中有些许发现，以下2个接口可能在免扫码进课堂中起到作用：
### 1. '/classroom/on-lesson' 
完整接口地址为：https://changjiang.yuketang.cn/api/v3/classroom/on-lesson  
对于带cookies的请求，他的响应为：
'''json  
{
  "code": 0,
  "msg": "OK",
  "data": {
    "onLessonClassrooms": [
      {
        "classroomId": "26948719",
        "classroomName": "2026秋复变上午班",
        "courseId": "3727650",
        "courseName": "复变函数与积分变换上午",
        "lessonId": "1822148440256865408",
        "role": 5,
        "openTeacher": false,
        "teacherAvatar": "https://qn-sx.yuketang.cn/avatar/wzJhLVPsrd06Hy1ibnXEEriclIzNz1icRibKibC14RB6Fkeh1iajwYVCKibLNKdU7ZmD7NJeDOLAr4FoXk0AP9Hqlxaicg",
        "clone": false
      }
    ]
  }
}
'''
其中lessionId就是课堂凭据。
### 2. '/api/v3/lesson/checkin'
完整接口地址为：https://changjiang.yuketang.cn/api/v3/lesson/checkin
顾名思义为签到接口。
请求信息：
'''json
{"lessonId":"1822148440256865408","source":42}
'''
lessonId为上一步获取的课堂凭据，ai分析：source为签到来源，42为电脑端签到。
根据搜索得到的信息：source 取值：二维码 = 21，APP = 23，公众号 = 5，暗号 = 22；用 21 或 23 最稳。
### 动态二维码分析
通过分析三张相同课程、不同时间动态二维码，其内容如下：
https://changjiang.yuketang.cn/api/v3/lesson/check-in/dynamic-qr-code?c=rcXLRvJmLEUbZWhNxLawwuBN2prUYbhJRbsTJOwUI0E&t=1795067493541&s=4DC81506EE236458&v=2

https://changjiang.yuketang.cn/api/v3/lesson/check-in/dynamic-qr-code?c=rcXLRvJmLEUbZWhNxLawwuBN2prUYbhJRbsTJOwUI0E&t=1795067485460&s=DBB0BA6505957B55&v=2

https://changjiang.yuketang.cn/api/v3/lesson/check-in/dynamic-qr-code?c=rcXLRvJmLEUbZWhNxLawwuBN2prUYbhJRbsTJOwUI0E&t=1795067501630&s=45B276BA182A7541&v=2