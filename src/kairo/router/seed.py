"""Labelled seed set for the router's stage-2 classifier.

One utterance per line, written the way speech-to-text delivers them
(lowercase, little punctuation, fillers, Indian-English phrasing). Labels:

* ``easy``: chit-chat, quick facts, one tool call
* ``show``: teach me / how do I / where is / guide me / draw it
* ``work``: bounded multi-step or needs careful reasoning (about 5 tools or fewer)
* ``agent``: long-running jobs: research, documents, coding, video, posting,
  sending messages or email, installs, routines and watchers, shopping
"""

from __future__ import annotations

_EASY = """
hi
hello there
good morning kairo
how are you doing today
what's up
tell me a joke
tell me something interesting
who are you
what's your name
are you there
you're awesome
i'm bored
good night
what is the capital of france
who is the prime minister of india
how far is the moon from earth
how tall is mount everest
when did india get independence
who wrote harry potter
what does serendipity mean
define photosynthesis
what is the meaning of ubiquitous
translate good morning to hindi
how do you say thank you in spanish
what's the weather like today
will it rain tomorrow
what's the temperature outside
is it going to be hot this weekend
what's on my calendar today
do i have any meetings today
when is my next meeting
how many days until christmas
what day is diwali this year
how many ounces in a cup
what is the population of japan
who won the ipl last year
what's the score of the india match
what is the speed of light
how old is the universe
what is a black hole
what is machine learning
what's an api
give me a fun fact
recommend a good movie
suggest a song for a rainy day
flip a coin
roll a dice
pick a random number between one and ten
spell necessary
what rhymes with orange
what's the opposite of generous
what's a synonym for happy
how many calories in a banana
is coffee bad for you
what time is it in london
what's the time in new york right now
convert 100 dollars to rupees
how much is one euro in rupees
what is bitcoin price today
open spotify for me quickly yaar
open the notes app please
set a reminder for tomorrow at nine to call the bank
remind me on friday to pay rent
add milk to my shopping list
what's my next alarm
read my latest notification
is my laptop charging
how's the traffic to the office
what's the news today
tell me the headlines
who is elon musk
what is chatgpt
what model are you using
which model are you on right now
are you running locally
thank you that was helpful
that's cool
nice work
can you hear me
say hello to my friend
sing me a song
tell me a story in two lines
what should i eat for dinner
give me a quick motivational quote
what's two plus two
how do you pronounce quinoa
what is the full form of nasa
what does ram stand for
when is the next full moon
what is the boiling point of water
mute notifications for an hour
turn on the hotspot
lower the volume on spotify a little
play some relaxing music
skip to the next episode
is it a holiday today
what is my ip address
whats the meaning of the word ephemeral
who invented the telephone
how many players in a cricket team
what's the distance from delhi to mumbai
how long does it take to boil an egg
what's a good name for a cat
tell me a riddle
do you like music
what can you do
are you better than siri
what's the date next monday
okay so what's the weather in bangalore
"""

_SHOW = """
teach me how to use pivot tables in excel
how do i change my wallpaper
how do i take a screenshot on windows
how can i connect my bluetooth headphones
how to add a printer in windows eleven
how do i turn on dark mode in word
where is the save button
where is the settings icon in teams
where's the export option in premiere
where can i find my downloads in chrome
show me how to crop a video in capcut
show me where the layers panel is
show me on the screen where to click
guide me through setting up a vpn
walk me through creating a new branch in vs code
step by step how do i install python
i don't know how to share my screen on zoom
i dont know how to use this app
i do not know how to merge cells
help me find the wifi settings
point to the record button
circle the submit button
highlight the menu i need
draw an arrow to the play button
draw a diagram of how dns works
explain how a neural network works with a diagram
explain the water cycle with a drawing
draw a graph of my spending
make a chart of this data on screen
visualize the sales numbers as a bar chart
show me a flowchart of the login process
how do i use the pen tool in figma
how can i change the font in powerpoint
how do i record my screen
how to split screen on my laptop
what am i looking at
what does this button do
which button do i press to mute
where do i click to change the resolution
teach me keyboard shortcuts for vs code
teach me photoshop basics
guide me to turn off startup apps
help me understand this chart
how would i add subtitles in davinci resolve
how should i set up two monitors
show me the steps to reset my password
show me the way to the control panel
how do i open task manager
how do i check my graphics card
how to clear cache in chrome
i don't know how to attach a file in outlook
where is the recycle bin
where are my screenshots saved
how can i find my ip address
teach me how to use git
explain recursion with a diagram
draw me a mind map of my project
sketch the architecture of a web app
can you draw a pie chart of these numbers
show me where the color picker is in paint
how do i rotate a pdf
how do i pin an app to the taskbar
how do i make a table in word
walk me through the obs settings for streaming
point out the error on my screen
where should i click to accept the invite
guide me how to apply a filter in excel
how do i add a new slide
show me how to install extensions in vs code
how do i use the snipping tool
how to change keyboard language
how do i create a folder
explain this graph to me with arrows
how do i undo in excel
how can i see hidden files
show me how to use this feature
where is the brush tool
i don't understand how to use the timeline in premiere
help me learn excel formulas step by step
show me how to send a voice note on whatsapp desktop
how to merge two pdf files
draw a box around the important part
how do i stop apps from running in the background
"""

_WORK = """
summarize this page
summarize this article for me
translate this paragraph to hindi
explain what this error means
what is this error on my screen
read this email and tell me what they want
rewrite this sentence to sound more professional
fix the grammar in this paragraph
find the pdf i downloaded yesterday and open it
find my resume and open it in word
rename these files with today's date
move all screenshots from the desktop to a new folder
compare these two products for me
what are the pros and cons of electric cars
explain quantum entanglement in detail
explain how the stock market works in simple terms
analyze this table and tell me the trend
check my calendar and tell me if i'm free at three
look up the weather for my trip next week and tell me what to pack
open chrome and search for cheap flights to goa
open youtube and search for lofi music
find the cheapest flight to delhi next friday
look up the opening hours of the nearest pharmacy
convert this table into a list
extract the phone numbers from this page
copy the text from this image
what does this document say about refunds
fill in this form with my details
calculate my monthly emi for a ten lakh loan at nine percent
make a packing list for a beach trip
plan my day based on my calendar
give me a summary of my unread emails
which of my files are taking the most space
check if any of my downloads are duplicates
find all the photos from last week
search my documents for the contract with acme
tell me what's in this screenshot
describe the image on my screen
what is wrong with this code
explain this function to me
proofread this text
make this paragraph shorter
turn these notes into bullet points
give me three title ideas for my video
brainstorm names for my startup
what should i reply to this message
draft a polite no to this invitation
help me decide between these two laptops
create a to do list from this email
open my notes and add today's tasks
set three reminders for my medicines at eight two and eight
close all my chat apps and turn on focus mode
open spotify play lofi and set volume to twenty
put chrome on the left and notes on the right and mute notifications
check the battery and tell me how long it will last
compare the prices on this page
read the top comments on this video
what is this website about
is this link safe
explain the difference between ram and storage in detail
help me write a short caption for this photo
find a recipe with eggs and spinach
which train should i take to reach pune by evening
calculate how much i spent on food this month from this sheet
sort this list alphabetically
what's the main point of this article
convert this word file to pdf
zip the files in my downloads folder
find the email from priya about the invoice
tell me the key dates in this document
give me a quick outline for my presentation
look at my screen and tell me what to do next
what's the best way to answer this question
solve this math problem on my screen
check my spelling in this document
find out when my passport expires from the scanned copy
make a shopping list for a week of healthy meals
open the last downloaded file
rename the folder on my desktop to projects
how many words are in this document
explain this chart on screen
look up the meaning of this word on screen
take a screenshot and save it to my documents
download this image to my pictures folder
what are the main differences between python and java
"""

_AGENT = """
research the best laptops under one lakh and make a comparison table
do a deep dive on electric vehicle startups in india
find out everything about the new tax rules and summarize them in a document
write a blog post about productivity tips
write an essay on climate change
write a report on our quarterly sales
draft a project proposal for the new app
write my cover letter for the google job
update my resume with my new job
write a script for my youtube video about ai tools
create a presentation on renewable energy
make a ten slide deck about our product launch
build me a website for my bakery
build a small app that tracks my expenses
write a python script to rename all my photos by date
fix the bug in my login code
debug why my tests are failing
refactor this project to use async
add unit tests to my repo
open a pull request with these changes
write a function that sorts users by age
code a snake game in javascript
edit my video and add captions
cut the silences out of my podcast recording
add subtitles to this video and export it
make a reel from my vacation clips
make a thumbnail for my new video
edit this video to be one minute long for instagram
post this photo on instagram with a caption
post my new video on youtube and linkedin
schedule posts for my instagram for the whole week
reply to all my unread linkedin messages
send an email to priya with the report attached
email my boss that i'll be late today
send a whatsapp message to mom saying i reached
message rahul on telegram about the meeting
text john that i'm running late
draft and send a thank you note to the interviewer
reply to this email and cc my manager
book a cab to the airport for tomorrow morning
book a table for two at an italian restaurant tonight
order biryani from swiggy
buy a new phone charger on amazon
purchase the cheapest flight to goa
pay my electricity bill
install python and set up a virtual environment
install docker and run this project
set up my new laptop with all my apps
configure my router settings
deploy my website to vercel
organize my downloads folder by file type
clean up my desktop and sort everything into folders
go through all my emails from this week and summarize the important ones
summarize this pdf and email it to priya
every morning send me a summary of the news
remind me every day at nine to drink water and track it
monitor my website and tell me if it goes down
keep an eye on the price of this laptop and tell me when it drops
watch my inbox and let me know when the bank replies
tell me when my download finishes and then shut down
in the background find all duplicate photos and delete them
while i'm away back up my documents to the drive
plan a three day trip to jaipur with hotels and an itinerary
plan my week with gym work and study time
compare the prices of iphone fifteen on amazon flipkart and croma
find me ten freelance clients and draft cold emails to them
create a spreadsheet of all my expenses from my bank statements
translate this whole book chapter into hindi and save it as a document
transcribe my meeting recording and send notes to the team
make a youtube video about the history of chess
create a logo for my brand
generate social media content for my bakery for a month
manage my instagram account and reply to comments
write and publish a linkedin post about my promotion
build a chrome extension that blocks distracting sites
set up a github repo for my project and push the code
migrate my notes from evernote to notion
backup my phone photos to google drive and organize them by month
apply to five jobs on linkedin for me
fill out all these forms and submit them
download all the lecture videos from this course and organize them
analyze my last year of spending and make a budget plan
learn my writing style and draft my newsletter
create a website and an app for my startup with a landing page
write a book chapter about my childhood
take your time and research the best investment options for me
over the next hour go through my codebase and document every function
for each file in this folder add a header and save it
"""


def _lines(block: str) -> list[str]:
    return [ln.strip() for ln in block.strip().splitlines() if ln.strip()]


SEED: list[tuple[str, str]] = [
    *((t, "easy") for t in _lines(_EASY)),
    *((t, "show") for t in _lines(_SHOW)),
    *((t, "work") for t in _lines(_WORK)),
    *((t, "agent") for t in _lines(_AGENT)),
]

__all__ = ["SEED"]
